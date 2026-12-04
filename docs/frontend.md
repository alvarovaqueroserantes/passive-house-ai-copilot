# Frontend

`web/` is the Next.js client: one page, four surfaces, and a streaming NDJSON reader that turns the
agent loop's events into an answer with its evidence attached. It renders no number of its own — a
figure on screen arrived in a tool payload or an evidence ref, and a citation resolves only against a
ledger the backend published. [architecture.md](architecture.md) covers the lifecycle it ends.

## 1. Stack and how it runs

| Layer | What | Where |
|---|---|---|
| Framework | Next.js App Router, `^16.3.4` | `web/package.json` |
| UI | React / React DOM `^19.2.0` | — |
| Styling | Tailwind CSS `^4` through `@tailwindcss/postcss`, over CSS custom properties | `web/src/app/globals.css`, `web/postcss.config.mjs` |
| Markdown | `react-markdown` + `remark-gfm` | `web/src/components/conversation/AnswerText.tsx` |
| Graph / charts | `@xyflow/react` with `dagre` layout; `d3-sankey`, `d3-shape`, `d3-color` | `ReactFlowGraph.tsx`, `SankeyDiagram.tsx` |
| Tests | Vitest + Testing Library on `jsdom`; Playwright | `web/vitest.config.mts`, `web/playwright.config.ts` |

```bash
cd web
npm run dev            # next dev -p 3001 -H 127.0.0.1
npm run build && npm start
```

`next.config.ts` adds `127.0.0.1` to `allowedDevOrigins` — the backend is bound there and Next
otherwise 403s asset requests carrying that origin — and sets `agentRules: false` so Next 16 does not
write its own `CLAUDE.md` over the repository's.

**The API base URL is a runtime value, not a build-time one.** `web/src/app/layout.tsx` is
`force-dynamic` and injects the server's `PLATFORM_API_BASE` as `window.__PLATFORM_API_BASE__` through a
`next/script` `beforeInteractive` tag (JSON-escaped, so a malformed value cannot break out of the
string literal). `apiBase()` in `web/src/lib/api.ts` reads that first, then `NEXT_PUBLIC_API_BASE`,
then `http://127.0.0.1:8011`. A `NEXT_PUBLIC_*` value is inlined by the compiler and would freeze one
backend origin into the image. The same script applies the theme class (`localStorage` key
`platform-theme`, OS preference as fallback) before hydration — hence `suppressHydrationWarning`.

**Identity is not the client's concern.** It sets no identity header and has no login of its own: in
production the oauth2-proxy in front of the service stamps `X-Forwarded-Email`, and every route is
owner-scoped server-side — another owner's thread, project or workbook is a 404, not a filtered row
([deployment.md](deployment.md)).

## 2. App structure and surfaces

**External-knowledge confirmation.** `conversation/KnowledgeSavePanel.tsx` is
mounted in `Conversation.tsx` and reads the authenticated conversation's
`knowledge-saves` endpoint on entry, after a turn ends, and on manual refresh.
It shows the exact bounded fetched text as plain text (not rendered HTML or
Markdown), source URL/date/hash, destination and permitted-use metadata. Only an
explicit confirm/cancel click sends the immutable `intent_version`; the client
never supplies replacement source text or authority. Current persisted receipts
survive reload, and a keyed conversation child plus request sequence guards
prevent stale responses crossing conversations. Confirmation sends no automatic
LLM turn. ES/EN labels distinguish pending, candidate, approved and revoked
states; a global candidate is not already public.

`web/src/app/` holds three files: `layout.tsx` (above), `globals.css` (the design tokens — every
colour is a CSS custom property and no component file carries a hex value), and `page.tsx`, the shell.

`globals.css` also carries three things a component must not re-invent:

- **`@utility focus-ring`** — the app's whole keyboard-focus treatment, in one definition. It was
  written out at 42 call sites; use the utility, never the three classes.
- **`--animate-*` tokens with their `@keyframes` inside `@theme`.** Tailwind emits a keyframe only
  when an `--animate-*` variable references it, so the pair travels together. Durations come from
  the same `--motion-*` scale as every transition.
- **`--measure` and `--lane-max`, and the rule that separates them.** `--measure`
  caps PROSE (`.md-answer`); `--lane-max` caps the COLUMN the prose sits in —
  tool cards, tables, the plan card. Cap the text, never the container. Six
  hard-coded width caps in three different values were replaced by these two.
- **`.platform-shell-main` is a four-track grid**: lane, separator, rail, strip.
  Every lane is placed EXPLICITLY, because auto-placement counts children and
  the rail is only mounted when open. `--rail-w` is the single source of the
  rail's width; the 360px literal used to exist twice.
- **`.platform-primary-surface` is a named container** (`container: platform-lane /
  inline-size`). Once the divider is draggable, a viewport query inside the lane
  is lying — ask the lane with `@min-[…]/platform-lane:`, not the window.
- **`@custom-variant dark (&:where(.dark, .dark *))`** — a LATENT contract: nothing in `web/src`
  uses a `dark:` utility today (the dark theme redefines tokens at `:root.dark`, which is why every
  component inherits it). `:where()` keeps specificity at zero, and `(.dark, .dark *)` covers the
  root element itself, which `.dark *` alone does not.

The surfaces are not routes and not independent tabs: `page.tsx` declares
`type Surface = "briefing" | "conversation" | "graph"` and they share state (file, conversation,
project, selected coordinate). Those ids live in the URL query string, so a reload — or a link sent
to a colleague — reopens the same analysis rather than recompiling a workbook.

Conversation sessions are independent within the page. Starting a new conversation moves the
previous `Conversation` component into a hidden background slot instead of unmounting it, so its
durable job continues while the reader asks another question. A completed background session
creates a sidebar notification; selecting it restores that conversation, file and project without
changing the URL of the conversation currently being read. The UI starts `POST /ask/jobs`, polls
`GET /jobs/{id}` and replays the persisted conversation when the job reaches a terminal state. A
reload, dropped connection or backend restart therefore recovers the same job instead of asking the
model twice. This is an in-browser concurrency guarantee backed by the server's durable job register.

| Surface | What the user does |
|---|---|
| **Conversation** (home) | Asks questions and reads answers. It is the only surface that works with no workbook attached — knowledge-only mode is first-class, and `page.tsx` offers example questions for it. Each turn is a durable job with progress polling, persisted-result recovery and cooperative Stop; the legacy stream remains only as a rolling-deploy compatibility fallback. Kept mounted (hidden, not unmounted) across surface switches so a turn survives navigation. |
| **Briefing** | The workbook's own KPI table, integrity panel, data-completeness and 4–6 suggested questions derived from the file's actual failures, straight from `GET /files/{id}/briefing` with no LLM in the path. File-gated. Owns the graph-compile poll (§6). |
| **Graph view** | Two modes: the derivation DAG for a cell (React Flow + dagre, top-down because `from → to` is the direction of calculation) and the energy-balance Sankey. Client ceiling ~300 nodes, no WebGL. File-gated. |
| **Cell inspector** | A right-hand drawer, opened by clicking any coordinate anywhere — a citation chip, a KPI row, a card. Shows coordinate, exact value, formula, named range and derivation chain from `GET /files/{id}/cell`. |
| **Sidebar** | `FileUpload` plus `ProjectSidebar`: projects, each with its own threads, and loose (workbook-less) threads in their own group. `ProjectSidebar` is the single place that loads projects and conversations; `ConversationList` is a pure view over whatever slice it is handed. |

## 3. Component catalogue

### Shell and surfaces — `web/src/components/`

| File | Role |
|---|---|
| `Briefing.tsx` | The briefing surface: KPI table, integrity/completeness panels, suggested questions, and the compile poll with its retry. |
| `Conversation.tsx` | The conversation surface: the turn list, durable job start/poll/recovery/cancellation, the compatibility stream switch over the eight event types, and reload-restore. |
| `ConversationList.tsx` | Thread rows — new, switch, rename on double-click, delete. Controlled; fetches nothing. |
| `ProjectSidebar.tsx` | Projects → their conversations, plus the loose group. The one loader of projects and threads. |
| `FileUpload.tsx` | The workbook's row: file picker, its own drop target, live percentage, and an honest statement of compile latency. Presentational — the state machine is `useIngest`. |
| `lib/use-ingest.ts` | Ingestion as one state machine, owned by the shell so a 10 MB transfer survives navigating and so every entry point (window drop, paste, picker) starts the same one. Single-writer: a second workbook while one is in flight is refused. |
| `DropOverlay.tsx` | `useWindowFileDrop` / `useWindowFilePaste` plus the full-window affordance. The window `dragover` handler is what stops the browser navigating to a dropped file and discarding the page. |
| `WorkbookStatus.tsx` | The top bar's workbook chip: uploading `%` → compiling `m:ss` → ready, or the failure's reason. Visible on every surface and on a phone, where the sidebar is an off-canvas drawer. |
| `Rail.tsx` | The right rail, generalised: a workbook cell (via `CellInspector`) or ANY structured tool result, opened from its card and rendered from the payload the turn already received — never re-run. `railLabel` keeps the smoke suite's `Cell inspector: {coord}` name. |
| `LiveTurn.tsx` | The turn in flight, in the top bar: the agent's own stage, elapsed, a way back to it, and Stop — reachable from every surface. Its Stop carries its OWN accessible name; the composer's owns `conv.stopAria`, which the smoke suite locates strictly and both buttons are in the DOM at once. |
| `RailStrip.tsx` | The rail's permanent 48px edge at desktop widths. Holds TWO slots that survive a close — closing the rail used to destroy what was in it. A slot with nothing in it is disabled but still named, which is what makes the lane read as part of the shell rather than as something that appears on a click. |
| `RailSeparator.tsx` | The draggable divider, hand-written. Drives `--rail-w`; carries the accessible name, the 24px pointer target and the focus ring that `react-resizable-panels` does not ship. See its header for why the dependency review passed and the dependency was not adopted. |
| `WorkbookSheets.tsx` | The upload receipt: the sheet names `UploadResult.preview` has always carried and nothing rendered. `sheetNames` is total over `unknown` because the shape is the server's. |
| `conversation/use-live-edge.ts` | Follow a streaming answer only from the live edge, plus the jump-back control. |
| `conversation/TrajectoryPanel.tsx` | The turn's shape, read back off `turn_events`. Each round is a disclosure open by default, carrying its measured EXTENT (`max(tEnd) − min(tStart)`, never the sum — a round's calls run concurrently), and each row a duration bar drawn to one scale across the whole turn. |
| `CellInspector.tsx` | The cell drawer, and the link into the graph surface. |
| `GraphView.tsx` | Mode switch between the derivation DAG and the Sankey. |
| `ReactFlowGraph.tsx` | Translates the backend's `{coordinate}` / `{from,to}` vocabulary into React Flow's `{id,position,data}` / `{id,source,target}` — the only place that translation happens. |
| `SankeyDiagram.tsx` | The annual heating balance from `GET /files/{id}/energy-balance`. When the balance cannot be found it renders the reason; an invented Sankey is indistinguishable from a real one. |
| `ConfirmDialog.tsx` | `role="alertdialog"` replacement for `window.confirm`; Escape cancels, focus lands on Cancel. |

### Conversation rendering — `web/src/components/conversation/`

| File | Role |
|---|---|
| `AssistantBubble.tsx` | One assistant turn, whole: phase strip, reasoning channel, tool cards, answer, lane summary, evidence table, footer, disclaimer, error card. Owns the `RefHoverContext` provider. |
| `UserBubble.tsx` / `Composer.tsx` | The user's own message; and the textarea, reasoning-effort selector, Send, Stop and plan-mode switch (§5). |
| `AnswerText.tsx` | Markdown renderer that resolves citations on the rendered text nodes rather than on the raw string. |
| `PhaseStrip.tsx` | `reading → thinking → working → answering`, plus the review badge when a turn stopped for the reader. |
| `ToolActivity.tsx` | One tool call narrated: what ran, how it ended, how long it took, and — expanded — the card for `result.card` or the raw payload. Distinguishes replayed / unresolved-live / still-running. |
| `TrajectoryPanel.tsx` | A per-turn toggle, not a fourth surface: reads `GET /conversations/{cid}/trace` for that turn's rounds, tool boundaries and durations. Hidden when the turn has no server-side id, because the route's default is "the latest turn" and that would be a fabricated provenance. |
| `IntegrityChips.tsx` | The four per-turn counters the backend already publishes on `done.usage` — `citation_value_mismatches`, `unresolved_citations`, `tool_failures`, `refused_calls`. A zero renders no chip. |
| `PlanCard.tsx` | Plan mode's checkpoint card. The plan itself is the turn's answer and is not re-rendered here; the card states that the turn stopped, that enforcement is soft, and offers the one button. |
| `SaveAnswer.tsx` / `SaveWorkbook.tsx` | The two objects that leave the product as files (§4.5). |
| `LaneSummary.tsx` | "Answer sources": how much of the answer rests on the workbook and how much on the corpus. |
| `atoms.tsx` | `SmallSpinner`, `ElapsedSeconds`, and the shared `COORD_BTN` style for inline coordinate buttons. |

### Cards, evidence and atoms

| File | Role |
|---|---|
| `ToolResultView.tsx` | The card registry and every card component (§4.3). |
| `conversation/CitationChip.tsx` | The chip for one resolved citation. Brain A and Brain B differ by shape, never by colour alone: a monospace coordinate with a dotted underline versus a prose label with a dashed underline and a `§` prefix. A Passive House constant the platform applied carries a "PH constant" word instead of the `§` (§4.8). |
| `conversation/citation-parse.tsx` | Tokenises brackets in model prose and classifies each one (§4.4). |
| `conversation/evidence-order.ts` | `evidenceForTurn` — the single derivation of the turn's deduped evidence and its 1-based numbering, shared by the bubble and the exporter. |
| `EvidenceTable.tsx` | The ledger, grouped by brain. |
| `SourceBadge.tsx` / `ref-hover.tsx` | The lane badge, which carries a text label and never colour alone (WCAG 1.4.1); and the cross-highlight between an inline chip and its evidence row, scoped to one bubble. The pass/fail/warn/unknown badge is `StatusIndicator`, inside `Briefing.tsx`. A second, unreferenced `StatusBadge.tsx` used to sit beside it — hardcoded English labels and its own, **different** pass/fail rule (a warn band at `v <= l * 1.05` the live one does not have) — and was deleted rather than left as a duplicate somebody could wire up. |

### Library — `web/src/lib/`

| File | Role |
|---|---|
| `api.ts` / `types.ts` | Every HTTP call and the NDJSON reader; and the wire contract, mirrored by hand from `ai-svc/app/events.py` and `evidence.py`. |
| `lanes.ts` | `LANE_BRAIN: Record<Lane, Brain>` — lane → brain declared once and exhaustively, so a new lane without a brain is a compile error. Beside it, questions about a ref rather than its brain: `isLicensed` and `isBodyEConstantLimit`. |
| `i18n.tsx` / `export-answer.ts` | One dictionary per locale and one `t()` (§5); and the renderer that turns one `Turn` into a self-contained HTML document. |

## 4. The streaming client

### 4.1 `api.ts`

`ask()` POSTs `/ask`, reads `X-Conversation-Id` off the response headers (fired through
`onConversationId` as soon as they land, long before the stream closes) and consumes the body line by
line: split on `\n`, keep the tail in a buffer, `JSON.parse` each line. A malformed line and an event
type outside the eight known ones are both surfaced as an `error` event, never silently dropped.
`Conversation.tsx` supplies an `AbortSignal`; Stop aborts it and the `AbortError` marks the turn
`aborted` rather than failed.

Routes the client calls:

| Purpose | Route |
|---|---|
| Ask | `POST /ask/jobs` (acknowledge immediately; poll the durable job and replay the persisted turn) |
| Upload | `POST /files/upload`, or `/files/chunked-upload/init` → `/chunk` → `/complete` above 8 MB. A failed chunk consults `GET /files/chunked-upload/{sid}/missing` and re-sends only what the server says it lacks. |
| Workbook reads | `GET /files/{id}/briefing`, `/cell`, `/energy-balance`, `GET /files/graph-status` |
| Threads | `GET/PATCH/DELETE /conversations[/{cid}]`, `GET /conversations/{cid}/trace` |
| Projects | `GET/PATCH/DELETE /phpp-projects[/{pid}]`, `POST /phpp-projects/resolve` |
| Jobs | `POST /jobs`, `POST /ask/jobs`, `GET /jobs/{id}`, `GET /jobs/{id}/output`, `POST /jobs/{id}/cancel`, `POST /jobs/{id}/cancel-request` |
| Artefact, health | `POST /files/{id}/artefact` then `GET /files/{id}/download`; `GET /status` |

`ApiError` carries the real status code so callers branch on it (404 versus a transient 5xx) rather
than pattern-matching a message, and FastAPI's `{"detail": …}` wins over the raw text. `apiUrl()` is
exported for the one caller needing an absolute URL in an `href` — a relative href resolves against
the page origin, `:3001` in development, while the API is `:8011`.

### 4.1.1 Durable conversation turns

`startAgentJob()` sends the user's message once and receives a conversation id plus a durable job
id. `Conversation.tsx` polls `getJob()` every 1.5 seconds, renders the server's phase/detail as
the live stage, retries transient status failures without resubmitting the question, and fetches
`getConversation()` exactly once when the job is terminal. `listJobs()` runs during reload so a
queued or running job whose browser disappeared is adopted and polled; failed and cancelled jobs
are also surfaced against the user's last message. `requestJobCancel()` records an explicit
cooperative cancellation intent; the UI keeps polling until the worker records `cancelled`.

The durable path has no interactive 600-second wall-clock deadline. The worker retains its own
round, provider and cancellation safety boundaries, and an operator may set
`PLATFORM_ASYNC_JOB_DEADLINE_S` to a positive wall-clock policy. The ordinary `POST /ask` stream is
still available for backwards-compatible embedded clients and keeps `PLATFORM_COPILOT_DEADLINE_S`.

### 4.2 Events into a turn

`conversation/turn-model.ts` defines `Turn` — the client-side shape of one turn — and `newTurn()`.
`Conversation.tsx` switches the eight event types onto it: `status` sets the stage, `reasoning` and
`text` accumulate, `tool_call`/`tool_result` append, `evidence` **merges** newly citable refs into the
turn's ledger so a citation resolves mid-stream, and `done` **replaces** that ledger with the
authoritative one plus `usage`, `lanes`, `disclaimer` and `review`.

The streaming ledger is a running best guess; `done`'s is the record. A turn that ends without a
`done` — an error, or Stop — drops the provisional ledger, because the backend persists none for such
a turn, and a citation that is a chip on screen and unverified after a reload is the defect.

`conversation/replay.ts` rebuilds a persisted turn into that same shape on reload:
`laneCountsFromLedger` recomputes the lane counts (never persisted, so never a third copy),
`toolCallsFromPersisted` rebuilds `{name, args}` cards from `StoredMessage.tool_calls` — the server
persists no `tool_result`, so a replayed card narrates what ran and never its outcome — and
`FILE_DISCLAIMER` is the documented client copy of `toolkit.DISCLAIMER`, a fallback for when `usage`
does not carry the real string. `conversation/narrate.ts` turns a call and its arguments into real
nouns rather than a generic "Analyzing…". Backend gates read both files **as source text** rather
than executing them; keep the disclaimer a single double-quoted literal and do not restate those
declaration lines in comments.

### 4.3 Cards

A successful `tool_result` may declare a `card` — the view its producer says the payload belongs in —
and the client routes on that, never on the tool name. `ALL_CARD_KINDS` in `lib/types.ts` is the value
`CardKind` is derived from, mirroring `events.CARD_KINDS`; `TOOL_VIEWS` maps kinds to components.

| Card kind | View | Shows |
|---|---|---|
| `kpis` | `KpiBreakdownView` | one KPI decomposed into the groups that add up to it |
| `recalc` | `RecalcView` | a measured before/after from a real recalculation |
| `options` | `ComponentOptionsView` | certified components the workbook itself offers for one lever |
| `graph` | `TraceImpactView` | which KPIs a cell reaches, and how far its forward cone spreads |
| `text` | `ReadResultView` | one long recovered string, paged |
| `compliance` | `ComplianceView` | criteria, limits and pass/fail against a named standard, led by `limits_source` |
| `plan` | `ChangePlanView` | an ordered set of proposed changes, not yet measured |
| `cells` | `CellsView` | workbook cells a search or walk returned, with what was scanned and cut |
| `passages` | `PassagesView` | corpus passages with source, licence and grounding |
| `findings` | `FindingsView` | defects in the workbook itself, with severity and suggested fix |
| `run` | `RunView` | long work that has been started: what it measures, how far it got |
| `generic` | — | no declared view; `ToolActivity` renders the raw payload |

The lookup is an own-property test on a `string`, so a malformed or unrecognised card falls back to
the raw payload rather than throwing, and each card sits in its own error boundary with the same
fallback — one card's failure is one card's failure, not a blank page.

### 4.4 Citations

`classifyCitation(inner, ledger)` decides what a bracket is, once, for every renderer. Precedence is
load-bearing:

| Kind | Condition | Renders as |
|---|---|---|
| `scrub` | the inner text is exactly `?` — the marker the backend substitutes for a destroyed id | a loud, labelled `[!]` in the fail palette: the platform's own finding that a citation was **fabricated** |
| `ref` | the id is in the turn's ledger (or a ledger id is embedded in model-invented syntax, anchored) | a `CitationChip`, numbered by `evidenceForTurn` |
| `unknown` | it looks like a ref id (`^[a-z][0-9a-f]{10}$`) but the ledger does not know it | a muted `[?]`: the server accepts this id, this client has not been told about it yet |
| `coord` | every comma-separated part matches a sheet coordinate | a button that opens the Cell Inspector |
| `text` | anything else | plain text |

`scrub` is checked first and cannot be shadowed by the ledger: the id was destroyed server-side, so
no later `evidence`, `done` or reload can resolve it. The two markers say different things — `[!]` is
certainly wrong, `[?]` usually is not.

### 4.5 Objects that leave

- **`SaveAnswer` → `lib/export-answer.ts`.** Renders the exact `Turn` on screen into a self-contained
  HTML document, client-side. It cannot be a server route: the server never persists `tool_result`, so
  a server-side renderer would number the evidence from a different input than the screen did. Both
  sides call `evidenceForTurn`, so the `[3]` in the file is the `[3]` on screen. It appears only on a
  finished turn with text and stamps `Turn.serverTurnId`, never the client UUID.
- **`SaveWorkbook`.** `POST /files/{id}/artefact` with the change set and the write slots the
  measurement excluded, then a real `<a href>` at `apiUrl(download_url)` to `GET /files/{id}/download`.
  It renders only when the recalculation was **verified** — a file is a stronger claim than a number —
  and the caption reads `parts_copied`/`parts_total` off the response rather than naming a constant,
  since the count depends on how many sheets the change touched.

### 4.6 What a streaming answer costs a long thread

`Conversation.patch` maps over every turn on every `text` event — correct, and it hands every turn
that did **not** change the same object identity it had. Nothing was reading that identity, so React
re-rendered the whole thread once per token. `AssistantBubble` and `UserBubble` are `memo`'d, which
is worth something only because the props are already stable during a stream: `onCoordinateClick`,
`onOpenInRail`, `onRetry` and `onRetryAfterError` are `useCallback`s whose deps do not move per
token.

Measured with [`Conversation.profile.test.tsx`](../web/src/components/Conversation.profile.test.tsx),
200 `text` events into a replayed thread, jsdom (which does no layout, so a browser pays more):

| prior turns | 1 | 5 | 20 | 50 |
|---|---|---|---|---|
| before | 7 ms | 10 ms | 20 ms | 45 ms |
| after | 5 ms | 5 ms | 4 ms | 5 ms |

That test is committed and asserts the **ratio**, not a duration — a wall-clock bound on a shared
runner is a flake, and "a long thread costs about what a short one costs" is the actual claim. The
day one of those callbacks becomes an inline arrow the comparison stops matching and the cost comes
back; nothing else here would say so.

### 4.7 Cards, and the fallback that is not one

`events.CardKind` is thirteen; `TOOL_VIEWS` holds twelve (every kind but `generic`). A spec declares
a card **if and only if** the client has a view for it, and the backend group tests hold that
biconditional in both directions — so adding one is a single edit that touches both sides or goes
red.

`submission` was added for `review_certification_submission`, and the trigger was not a new payload
shape. `cert_review.review_submission` had begun **ordering its own return dict** so that `summary`
survives the client's raw-JSON fallback: its comment reads *"the client slices the first 2,000
characters"* and, with `requirements` first, *"the counts a reader needs to see sat past the cut"*.
A producer arranging its payload around a consumer's debugging aid is that aid doing a job it was
never meant to do. `SubmissionView` leads with the four counts and keeps the four statuses apart —
`not_evaluable_by_platform` is not a gap the platform could close (no certifier-accepted psi solver
is embeddable here) and rendering it beside `missing` would promise work nobody can do.

And **the fallback now says when it cut**. `.slice(0, 2000)` ended mid-token with no marker, on the
one surface whose job is to show what actually arrived.

Twelve tools still declare no card and take that fallback. `query_passivhaus_metric` and
`get_thermal_bridge_data` were declared and then **withdrawn**, and the reason is on record in
`events.py`: `tests/test_tool_specs_graph_and_compare.py` already carried one — *"returns indicative
defaults for 23 of its 28 entries, so a table would lend them a precision they do not have"* — and
re-measuring `data/junction_catalog.json` found exactly 23 of 28 entries sourced *"conservative
engineering default — indicative, verify with FEM"*. A card typesetting such a psi as the answer is
the estimate-shown-as-certified failure in a new place. The others (`compare_files`, `find_levers`,
`anchor_quantity`, `read_file`, `explain_number`, `lookup_reference_data`, …) each need their own
kind and view and are not done.

### 4.8 Saying how strong a claim is

`PublicationStatus` displays the server's [material-publication contract](material-publication.md)
in ES/EN: checked material claims, partial, blocked or unverified. This is not a
certification badge. The shared `lib/material-publication.ts` guard bounds the payload
and checks text/ledger consistency; hash *shape* is checked in the browser, while
the backend verifies hash/snapshot agreement. Live completion and `replayTurns`
retain the same publication, and saved HTML embeds its exact inert JSON record.
Corrupted records withhold their body; legacy records remain explicitly unverified.
Typed answers number evidence from the final persisted ledger so live/replay/export
do not change citation numbering. Historical provenance and assumptions are disclosed
on demand, without another request or model call.

**A compliance limit is labelled by where it came from, not by its authority.** A
Passive House constant the platform applies because the workbook states no limit is
published as `structured_reference`, and `publication.authority.structured_reference`
reads "Structured reference data", which a reader takes for a Body E dataset's own
figure. The claim's optional `limit: {source, exactness}` block
(`material_claims._limit_provenance`) chooses the words instead:
`claimAuthorityLabel` in `lib/material-publication.ts` gives the server's
`body_e_constant_limit` sentence for `body_e_constant`, and the authority word plus "limit
read from this workbook's own criteria cell" for `workbook`. `claimLimitExactness`
shows any exactness other than `exact` as the payload spells it. Both the panel and
the saved HTML call these two functions. `claimValid` withholds a limit block that
contradicts its authority: a Body E constant with any authority but
`structured_reference` or any exactness but `not_from_workbook`, or a workbook limit
with an authority other than `workbook_cached`/`workbook_recalculated`, or exactness
`not_from_workbook`. The authority allowlist is unchanged. The tests run on
`fixtures/material-publication-limits.json`, the publisher's real output;
`ai-svc/tests/test_web_limit_publication_fixture.py` rebuilds it and fails if the
fixture or the web's Body E-constant words drift from `material_claims`.

**The same constant as an evidence ref is not Body E knowledge either.** `read_file`
and `check_compliance` mint it as a `record` in `reference_data` with
`limit_source: "body_e_constant"`, and the surfaces that route on the lane alone
called it Body E knowledge: a `§` chip reading "Body E knowledge source: …", a row
under "Body E knowledge", and "1 Body E data" in the lane summary. `isBodyEConstantLimit`
in `lib/lanes.ts` asks about the ref, as `isLicensed` does, and every surface
that names a source asks it before the lane: `CitationChip` has a fifth shape (a
"PH constant" word where the `§` would be), `EvidenceTable` a "Passive House
constants" section under the `publication.limit.body_e_constant` sentence, and
`LaneSummary` takes those refs out of their lane's count using the ledger the
counts were built from. `SourceBadge`'s `limitSource` replaces the lane's word,
and `BodyEConstantLimitTag` puts the same badge beside a Body E-constant limit in the
compliance card and the briefing's KPI table, whose rows carry `limit_source`
too. The saved answer names a constant's evidence row, lists it as
`body_e_constant` in its header, and no longer gives a turn that cites only a
carried constant the corpus disclaimer ("no workbook was opened").
The lane and `LANE_BRAIN` are unchanged: the ref is still Brain B's lane, just
not described as the Body E's own figure. Threads saved between 9569135
(2026-09-18) and #197 hold the same record with no `limit_source`; the predicate
also knows it by `BODY_E_CONSTANT_DATASET`, which
`test_web_limit_publication_fixture.py` holds to the two `toolkit.py` sites that
mint it. The tests (`conversation/body_e-constant-ref.test.tsx`,
`Briefing.limit-source.test.tsx`, the compliance-card block of
`ToolResultView.test.tsx`) render the fixture's refs and that older shape.

Two vocabularies reach `VerificationChip`, and it knew one. `evaluate_change` sends
`verification.status` (`verified` / `no_changes_applied`); every **sweep row** sends `recalc_status`
straight off `phpp_graph_eval`, whose success value is `exact`, with `unverified`, `failed` and
`broken_by_change` for the three ways it does not succeed. The test was `status === "verified"`, so
every successfully measured variant — the numbers a sweep exists to produce — was painted warn and
captioned *"Not verified. Read these numbers as indicative, not exact."*, and the three failures got
that same caption. `RECALC_STATUS` names all six with a tone and a translated explanation. An
unknown status stays weaker than verified and shows its raw token, because guessing in the
reassuring direction is the one mistake this chip must not make.

The **`citation_value_mismatches` chip opens**. `brain._value_mismatches` has always returned one
`{figure, ref, value, label}` per mismatch and `usage["citation_value_mismatch_details"]` carries
the first `MAX_MISMATCH_DETAILS` (8) — its own comment says "the count is the metric; the pairs are
what makes it auditable" — and the client read the count and dropped the pairs. `mismatchDetails`
validates every field and drops a malformed row rather than coercing it: a row names a figure the
*answer* printed against a value a *cell* holds, so repairing one would invent the kind of claim the
chip exists to expose. A list shorter than its own count says so.

An **unverified baseline still reports no KPI at all**, and that is enforced on the backend:
`toolkit.evaluate_change` returns `evidence.error(code="RECALC_UNVERIFIED")` with the guidance
*"No KPI is reported, because an unverified one would be a guess."*, which the tool card renders
(§4.3). The client has nothing to suppress, and must not acquire anything to suppress.

### 4.9 Retry, after the connection failed rather than the turn

The durable worker is independent of the browser connection. A dropped connection is therefore a
polling/recovery event, not a new model request: the worker continues, persists the assistant turn,
and the next `listJobs()`/`getJob()` cycle adopts it. The legacy stream still has the older
`POST /ask` disconnect semantics, so its error card is handled conservatively.

The error card's Retry still goes through `Conversation.retryAfterError`, not `send`: it re-reads
the thread and the durable job register first. If the server's last message is an assistant one it
adopts the whole thread (`replayTurns`, shared with the reload path) and starts nothing; if a job is
still active, the normal reload/poll path is allowed to finish it. Only a genuinely terminal
failure with no persisted assistant answer starts a new job.

"Ask again" and "Deeper" keep calling `send` directly: those are new questions, not a reader trying
to recover one.

## 5. Plan mode and i18n

The plan switch in `Composer.tsx` is a `role="switch"` that sends `plan_mode` as a **level** in the
`/ask/jobs` body — never a literal `/plan` message, because a control whose behaviour depends on the words
it types behaves differently in another language and the default locale is Spanish. `api.ts` guards it
with `typeof === "boolean"`: `false` is a real instruction and must travel, `null` means "not known
yet" and is omitted. A fresh thread starts at `false`; an existing one starts at `null` until the
replay reports its state. The switch is visible only when a workbook or project is attached.

`lib/i18n.tsx` holds one dictionary per locale for `en` and `es`, with `DEFAULT_LOCALE = "es"`. Both
render passes start at the default and detection runs in an effect — never in a `useState` initialiser
— so server and client agree on the first paint; the choice persists under `localStorage` key
`platform-locale`, and a missing key falls back to English and then to the key itself.

**Nothing user-visible is a literal.** [`lib/i18n-coverage.test.ts`](../web/src/lib/i18n-coverage.test.ts)
reads every `.tsx` under `src/` as source and fails on a string literal in `aria-label`,
`aria-description`, `aria-roledescription`, `aria-placeholder`, `title`, `placeholder`, `alt` or
`label` — the slots a person reads or a screen reader speaks. It also holds the two dictionaries to
the same key set, and refuses an `es` value copied verbatim from `en` unless the key is on a named
list of units and brand terms (`Uf`, `KPI`, `Sankey`, …). Both halves are needed: a *missing* key
falls back to English silently, and a *copied* one never even reaches the fallback.

What it does **not** cover, deliberately: `app/layout.tsx`'s `metadata` — the browser tab title and
the description crawlers read — is generated on the server, and the locale lives in `localStorage`,
which the server cannot see. Localising it means moving the locale into a cookie.

## 6. Graph-status polling

Compiling a workbook's formula DAG is a background job on the backend's single-worker `workbook` lane.
`Briefing.tsx` polls `GET /files/graph-status` every 3 s to a **wall-clock ceiling of 10 minutes**,
reading the job register's verdict off `GraphStatus.compile`:

| Verdict | Behaviour |
|---|---|
| `failed`, `cancelled` | the poll ends **immediately** with the register's own `detail`, and the retry button becomes "queue another compile" |
| `queued` | the copy says the wait is somebody else's — a lane of one worker — rather than showing a ticking counter that reads as your compile being slow |
| otherwise | keep polling; on the ceiling, report the timeout |

**Every compile the client asks for goes through `POST /jobs` with `graph_compile`, never through
`GET /briefing`.** The briefing is the lazy-compile trigger — it compiles inline, 70.20 s measured
cold, holding a request thread outside the lane and the session gate, with no job row to show
progress against or cancel. That applies to the first compile as much as to a retry: `graph-status`
only *watches*, so when it reports `ready: false` with `compile` absent (or `done`, meaning the graph
was compiled and has since been evicted), `load()` queues one before it starts polling. A `queued` or
`running` verdict needs nothing; `failed` and `cancelled` deliberately do **not** auto-requeue, so the
register's reason reaches the reader and pressing Retry stays their decision. A 409 is not an error
in either path — it means a compile for this workbook is already queued or running, which is the
state the client was asking for. `page.tsx` reuses the same endpoint for the sidebar readiness chip —
never a second signal.

**Neither poll runs while the tab is hidden.** Both waits go through
`sleepVisible` ([`lib/poll.ts`](../web/src/lib/poll.ts)), which waits the interval and then, if
`document.visibilityState` is `hidden`, waits for the page to be shown — at which point it fires
immediately rather than after another interval, because a returning reader is looking at a number
that may be ten minutes old. Before that, two loops polled the same file at the same cadence
whether or not anyone was watching: 40 requests a minute per open workbook, each reading up to 200
job rows out of SQLite on the machine that was compiling. The ceiling is wall-clock **because** the
wait pauses — a count of polls stopped being a measure of elapsed time, and the timeout sentence
quotes seconds.

The long-poll form (`GET /jobs/{id}/output?timeout_ms=`) is deliberately **not** used here: it
blocks until the job is *terminal*, so a client waiting on it would learn nothing about `stage`
(`reading` → `graph` → `knowledge` → `validations` → `saving`, which `WorkbookStatus` renders) or
about `queued` for up to 30 s at a time. There is no long-poll form of `graph-status`.

## 7. Testing

```bash
cd web
npx tsc --noEmit && npx eslint . && npx next build && npx vitest run   # the gate
npm run test:coverage                                  # coverage table
npx playwright test                                    # smoke + a11y, local only
```

`npm test` is `vitest run`. Three settings in `web/vitest.config.mts` and `web/vitest.setup.ts` are
load-bearing:

- `resolve.alias { "@": ./src }` — without it `@/lib/i18n` is unresolvable and files fail to transform.
- the config must be **`.mts`** — as `.ts`, Vite warns that ESM syntax is being loaded as CommonJS.
- `setupFiles` must call React Testing Library's `cleanup` in an `afterEach`. RTL auto-cleans only
  when a global `afterEach` exists; without it the symptom is not an error — `getByText` finds a node
  rendered three tests earlier.

`coverage.include` is **all of `src/`**, excluding the tests themselves and the type-only
`lib/types.ts`. It named five modules until F5.10, which is the same defect its own comment
describes one level up: a coverage figure is a statement about a denominator, and a hand-picked one
makes the number true and the impression false. Measured both ways on one run, 2026-09-09 — the five
files **94.32 % of 282 lines**, all of `src/` **61.19 % of 2,518**. 282 lines is 11 % of the client.

**ESLint 9, flat config** (`web/eslint.config.mjs`), and `next lint` is not the entry point — Next 16
removed it. The two `eslint-config-next` subpaths are imported as flat arrays; running them through
`FlatCompat` fails at load with "Converting circular structure to JSON". It exists because four
`eslint-disable react-hooks/exhaustive-deps` comments were suppressing a linter that did not run, and
it earned its place on the first run by finding eighteen dead imports and destructured bindings —
four of them left behind by this phase's own `replayTurns` extraction. The React Compiler rules
(`set-state-in-effect`, `refs`, `static-components`, `preserve-manual-memoization`) are **warnings**
with the reason stated per rule: they fire 28 times on patterns the codebase documents as required,
the compiler is not enabled here, and 28 suppression comments would each be a claim that somebody
considered the hazard.

Tests named `DEFECT:` assert current wrong behaviour on purpose — **invert the one you fix; never
delete it.** Count them rather than trusting prose: `grep -rn 'DEFECT' web/src`.

`web/tests/a11y.spec.ts` scans four assembled surfaces with **axe-core** against `wcag2a`,
`wcag2aa`, `wcag21a` and `wcag21aa` — violations only, never axe's "incomplete", and never
`best-practice`. It is the first thing here able to see a defect BETWEEN two components, and it found
two on its first run, both contrast: the accent used for coordinate buttons measured 4.47:1 on a
failing KPI row's pale-red background (`--accent` is `blue-700` now: 6.54:1 on white, 5.98:1 there),
and two evidence-lane badges were at 3.99 and 3.54 on their own tints. Its last test injects an
`<img>` with no `alt` and requires the same scan to report it — a misconfigured `AxeBuilder` finds
zero violations and looks exactly like a clean page.

`web/tests/smoke.spec.ts` is the Playwright suite: 12 specs driving a real browser, no mocks and no
fixtures. It needs the frontend on `:3001`, the backend on `:8011` and a pre-compiled workbook;
`playwright.config.ts` starts no servers, sets `retries: 0` (auto-retrying masks regressions) and a
660 s timeout covering the backend's 600 s turn deadline. **It writes into the live database** — there
is one local instance, so row counts move when it runs. `vitest.config.mts` excludes `tests/**`.

## 8. How to extend

**Add a card view kind.** Add the name to `CardKind`/`CARD_KINDS` in `ai-svc/app/events.py`, declare
it on the producing tool's spec, mirror it into `ALL_CARD_KINDS` in `web/src/lib/types.ts`, then add
the component and its `TOOL_VIEWS` entry in `ToolResultView.tsx`. A kind with no registry entry
renders the raw payload, so union and registry move together. Backend tests parse
`ToolResultView.tsx` as source text and find the literal by the string `const TOOL_VIEWS`; rename it
only in the edit that re-points all of them.

**Add a surface.** Extend `Surface` in `web/src/app/page.tsx`, add the nav entry and the conditional
block. Only Conversation stays mounted across switches, so a new surface with a polling effect must
tolerate being torn down; reach the Cell Inspector by threading `onCoordinateClick`.

**Add a test.** Unit tests live beside the module as `*.test.ts(x)` under `src/` and must not need a
server; anything needing a live backend belongs in `web/tests/` as a Playwright spec. Build inputs
through the path production uses — a fixture the wire never carries is a test that cannot fail.

## Where to go next

[architecture.md](architecture.md) — the two brains and the request lifecycle ·
[api.md](api.md) — the routes this client calls and the NDJSON contract ·
[ai-agent.md](ai-agent.md) — the loop that produces the events ·
[development.md](development.md) — setup and gates ·
[deployment.md](deployment.md) — how the container is served
