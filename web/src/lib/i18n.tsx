/**
 * i18n — one dictionary per locale, one t() for the whole app (P9).
 *
 * The app shipped half-English / half-Spanish (audit finding A7); this module
 * makes locale a first-class setting: detected from the browser, persisted in
 * localStorage ("platform-locale"), overridable from the sidebar footer, and applied
 * to <html lang> so assistive tech hears the right language too.
 *
 * Default is Spanish (the platform's operating docs and its owner work in ES);
 * a toggle in the footer flips to English at any time and the choice survives
 * reloads. Missing keys fall back to English, then to the key itself, so a
 * typo never blanks a label.
 */
"use client";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";

export type Locale = "en" | "es";
export const LOCALES: Locale[] = ["en", "es"];
export const DEFAULT_LOCALE: Locale = "es";

type Vars = Record<string, string | number>;

const en: Record<string, string> = {
  "publication.label": "Material-claim publication",
  "publication.validated": "Material claims checked",
  "publication.partial": "Partially checked",
  "publication.blocked": "Material claims withheld",
  "publication.unverified": "Not material-validated",
  "publication.legacy": "No material-claim validation recorded",
  "publication.invalid": "Publication integrity check failed",
  "publication.withheld": "This answer has been withheld because its publication record is inconsistent. Reload the conversation or ask again; do not rely on the affected answer.",
  "publication.scope": "Checks cover the published claims and their source bindings, not every interpretation. This does not certify the building or the scientific accuracy of a source.",
  "publication.details": "Claim provenance and limitations",
  "publication.historical": "Historical publication snapshot. It does not confirm that the workbook or sources are unchanged today.",
  "publication.hash": "Publication SHA-256",
  "publication.unresolved": "Unresolved obligation",
  "publication.derivation": "Recorded derivation",
  "publication.authority.workbook_cached": "Cached workbook value",
  "publication.authority.workbook_recalculated": "Recalculated workbook value",
  "publication.authority.derived": "Derived result",
  "publication.authority.structured_reference": "Structured reference data",
  "publication.authority.source_quotation": "Attributed source quotation",
  "publication.authority.supplied_input": "User-supplied input",
  "publication.authority.recorded_project_statement": "Recorded project statement",
  "publication.limit.bodye_constant": "Passive House constant applied by this platform — not from this workbook, and not a citation of the standard",
  "publication.limit.workbook": "Limit read from this workbook's own criteria cell",
  "publication.limit.exactness": "Limit exactness",
  "publication.context.file_id": "Workbook",
  "publication.context.workbook_hash": "Workbook SHA-256",
  "publication.context.scenario_id": "Scenario",
  "publication.context.scenario_ids": "Scenarios",
  "publication.context.calculation_id": "Calculation",
  "publication.context.calculation_version": "Calculation version",
  // ── common ───────────────────────────────────────────────────────────────
  "common.cancel": "Cancel",
  "common.close": "Close",
  "common.delete": "Delete",
  "common.retry": "Retry",
  "common.loading": "Loading…",
  "common.pass": "Pass",
  "common.fail": "Fail",
  "common.unknown": "Unknown",
  "common.noLimit": "No limit",
  "common.notComputed": "Not computed",

  // ── navigation / shell ───────────────────────────────────────────────────
  "nav.briefing": "Briefing",
  "nav.conversation": "Conversation",
  "nav.graph": "Graph view",
  "nav.fileGraphReady": "File graph ready",
  "nav.fileGraphCompiling": "File graph compiling",
  "nav.fileGraphUnavailable": "File status unavailable",
  "nav.compiling": "compiling…",
  "compile.reading": "Reading the workbook",
  "compile.graph": "Compiling the dependency graph",
  "compile.knowledge": "Reading the vocabulary",
  "compile.validations": "Checking the workbook's own rules",
  "compile.saving": "Saving it for next time",
  "nav.queued": "waiting to compile",
  "nav.statusUnavailable": "status unavailable",
  "shell.sidebarNav": "Projects and conversations",
  "shell.openSidebar": "Open projects and conversations",
  "shell.mainContent": "Main content",
  "shell.backendStatus": "Backend status",
  "shell.surfaces": "Surfaces",
  "shell.noWorkbook": "No workbook attached",
  "cmd.open": "Search and commands",
  "cmd.shortcutHint": "Search",
  "cmd.placeholder": "Search surfaces, conversations and actions…",
  "cmd.empty": "Nothing matches that.",
  "cmd.results": "Results",
  "cmd.groupSurfaces": "Surfaces",
  "cmd.groupThreads": "Conversations",
  "cmd.groupActions": "Actions",
  "cmd.needsWorkbook": "needs a workbook",
  "cmd.close": "Close the command palette",
  "cmd.cycleTheme": "Switch theme",
  "footer.connecting": "Connecting to backend…",
  "footer.corpus": "{components} components · {buildings} buildings · {climates} climates",
  "theme.dark": "Dark theme",
  "theme.light": "Light theme",
  "theme.system": "System theme",
  "theme.change": "{label} — click to change",

  // ── welcome ──────────────────────────────────────────────────────────────
  "welcome.uploadTitle": "Upload a PHPP workbook",
  "welcome.uploadDesc":
    "Ask anything. Every number in the answer traces to its cell in your workbook, or to the BODYE standard it came from.",
  "welcome.uploadBullet1": "Auto-generated briefing from the workbook graph — no LLM, no guessing",
  "welcome.uploadBullet2": "Suggested questions derived from your file's actual failures",
  "welcome.uploadBullet3": "Every number carries a source badge: file · exact, file · cached, BODYE ref",
  "welcome.uploadBullet4": "Click any number to open the derivation chain",
  "welcome.askTitle": "Ask without a workbook",
  "welcome.askDesc":
    "Ask about Passive House design, the BODYE standard, certified components or built projects — grounded in the BODYE knowledge base and reference datasets, no file required.",
  "welcome.or": "OR",
  "welcome.credential": "{components} certified components · {buildings} built projects · {climates} climates",

  // ── upload ───────────────────────────────────────────────────────────────
  "upload.aria": "Upload PHPP workbook — drag and drop or click to browse",
  "upload.drop": "Drop your PHPP workbook here",
  "upload.click": "or click to browse — .xlsx, .xlsm, .xls",
  "upload.privacy": "Every number in the answer traces to its cell. No data leaves your workbook.",
  "upload.uploading": "Uploading…",
  "upload.compileNote":
    "Graph compile typically takes 30–90 s for a full PHPP workbook (88 s measured on the reference workbook).",
  "upload.onlySupported": "Only .xlsx, .xlsm and .xls PHPP workbooks are supported.",
  "upload.sheetsTitle": "{n} sheets read",
  "upload.sheetsOne": "1 sheet read",
  "upload.sheetsSample": "Showing the first {shown} of {total}.",
  "inspector.inputsSample": "Showing {shown} of {total}.",
  "inspector.truncatedAt": "Trimmed from depth {depth}: {shown} of {total} shown",
  "upload.sheetsHelp": "Name any of these in a question to point at it.",
  "upload.sheetsUnreadable": "The sheet names could not be read from this file.",
  "upload.progress": "Upload progress: {pct}%",
  "upload.progressUnknown": "Uploading {name} — the browser cannot report progress for this transfer",
  "ingest.uploadingUnknownAria": "Uploading {name}",
  "upload.piiOne": "1 name redacted from the file preview.",
  "upload.piiMany": "{n} names redacted from the file preview.",
  "upload.replace": "Replace",
  "upload.replaceAria": "Replace the attached workbook",
  // ── P3 ingestion ────────────────────────────────────────────────────────────
  "ingest.dropAnywhere": "Drop it anywhere",
  "ingest.uploadingAria": "Uploading {name} — {pct}% done",
  "ingest.oneAtATime": "One workbook at a time. Wait for the current upload to finish.",
  "ingest.failed": "The upload failed.",
  "ingest.dismiss": "Dismiss this message",
  "ingest.pasted": "Workbook pasted",
  // ── P4 rail ─────────────────────────────────────────────────────────────────
  // ── narration for the twelve tools that used to print raw JSON args ─────────
  "conv.narrateKpiBreakdown": "Break down {kpi}",
  "conv.narrateKpiBreakdownBare": "Break down the KPI",
  "conv.narrateTraceImpact": "Trace what {target} affects",
  "conv.narrateTraceImpactBare": "Trace the impact",
  "conv.narrateChangePlan": "Plan a change · {intent}",
  "conv.narrateComponentOptions": "Certified options for {lever}",
  "conv.narrateComponentOptionsBare": "Certified component options",
  "conv.narrateAnchorQuantity": "Anchor {quantity} to the workbook",
  "conv.narrateSearchDesign": "Search designs for {kpi}",
  "conv.narrateNodeNeighbors": "Neighbours of {node}",
  "conv.narratePhMetric": "Compute {metric}",
  "conv.narrateThermalBridge": "Thermal bridge {junction}",
  "conv.narrateSearchNodes": "Search the graph · \"{query}\"",
  "conv.narrateTraceCell": "Trace {coord}",
  "conv.narrateProposeChange": "Propose {action} · {target}",
  // ── P6 live turn ────────────────────────────────────────────────────────────
  "trajectory.roundSpanLabel": "How long this round's rows span — not the sum of them: the loop runs a round's calls concurrently",
  "live.working": "Working",
  "live.aria": "Answer in progress — {stage}, {seconds} seconds elapsed",
  "live.goTo": "Go to the answer in progress",
  "live.stopAria": "Stop the answer in progress",
  // ── P/2026 rail strip ───────────────────────────────────────────────────────
  "rail.resizeAria": "Resize the side panel",
  "rail.resizeValue": "Side panel takes {pct}% of the width",
  "rail.stripAria": "Side panel",
  "rail.slot.cell": "Show the cell inspector: {name}",
  "rail.slot.tool": "Show the tool result: {name}",
  "rail.slotCellEmpty": "No cell open yet — click a coordinate in an answer",
  "rail.slotToolEmpty": "No tool result open yet — open one from a tool card",
  "rail.close": "Close the panel",
  "rail.open": "Open beside the answer",


  // ── sidebar / history ────────────────────────────────────────────────────
  "sidebar.history": "History",
  "sidebar.projects": "Projects",
  "sidebar.loose": "Loose conversations",
  "sidebar.projectUnavailable": "Project unavailable",
  "sidebar.newConversation": "New conversation",
  "sidebar.newInProject": "New in this project",
  "sidebar.attachHint": "Attach a PHPP to start a project.",
  "sidebar.noThreads": "No conversations yet.",
  "sidebar.noLoose": "No loose conversations.",
  "sidebar.untitled": "Untitled",
  "sidebar.deleteThreadTitle": "Delete conversation",
  "sidebar.deleteThreadMsg": "Delete “{title}”? Its messages are deleted too.",
  "sidebar.deleteProjectTitle": "Delete project",
  "sidebar.deleteProjectMsg": "Delete “{title}”? Its conversations are NOT deleted — they become loose threads.",
  "sidebar.renameProject": "New project name",
  "sidebar.renameThread": "New title",
  "sidebar.deleteAria": "Delete {title}",
  "sidebar.loadError": "Could not load the full history.",
  "sidebar.renameHint": "{name} · double-click to rename",
  "sidebar.expand": "Expand {name}",
  "sidebar.collapse": "Collapse {name}",
  "sidebar.closePanel": "Close panel",
  "sidebar.title": "Projects and conversations",
  "sidebar.openTitle": "Open projects and conversations",
  "sidebar.dismiss": "Dismiss notice",
  "sidebar.backgroundRunningOne": "1 conversation is still answering in the background.",
  "sidebar.backgroundRunningMany": "{n} conversations are still answering in the background.",
  "sidebar.backgroundReadyOne": "A background conversation has a new answer.",
  "sidebar.backgroundReadyMany": "{n} background conversations have new answers.",
  "sidebar.backgroundOpen": "Open the new answer",
  "sidebar.joinedProject": "You already had a project for “{name}” — this conversation joins it.",
  // ── thread search (ConversationList.tsx) ─────────────────────────────────
  // The list is capped at 100 rows by its loader; search is how the rest of a
  // long history is reached at all. `searchScope` says out loud that the query
  // is account-wide, because the box sits under the "Loose conversations"
  // heading and its results are NOT limited to that group.
  "sidebar.searchPlaceholder": "Search…",
  "sidebar.searchAria": "Search conversations by title",
  "sidebar.searchClear": "Clear the search",
  "sidebar.searchBusy": "Searching…",
  "sidebar.searchNone": "No conversation title contains “{q}”.",
  "sidebar.searchOne": "1 match — searched across all your conversations.",
  "sidebar.searchMany": "{n} matches — searched across all your conversations.",
  "sidebar.searchManyAtCap":
    "{n}+ matches — showing the first {n}. Narrow the search to see the rest.",
  "sidebar.searchFailed": "The search failed. Showing nothing rather than a stale list.",
  "time.now": "now",
  "time.min": "{n} min",
  "time.hour": "{n} h",
  "time.day": "{n} d",
  "time.date": "{date}",

  // ── briefing ─────────────────────────────────────────────────────────────
  "briefing.kpis": "Verification KPIs",
  "briefing.integrity": "Workbook integrity",
  "briefing.questions": "Questions about this file",
  "briefing.derivedFrom": "derived from {n} failing KPI{s}",
  "briefing.cycles": "Cycles",
  "briefing.crashed": "Crashed cells",
  "briefing.unresolved": "Unresolved refs",
  "briefing.noKpis": "No KPIs extracted.",
  "briefing.kpiTableAria": "Workbook KPIs (scrolls horizontally)",
  "briefing.compiling": "Compiling formula graph for {name}",
  "briefing.queued": "Waiting to compile {name}",
  "briefing.queuedDesc":
    "Another workbook is compiling. This deployment runs one at a time, so yours starts as soon as that one finishes.",
  "briefing.compile.failed": "The formula-graph compile failed: {detail}",
  "briefing.compile.failed.bare": "The formula-graph compile failed on the server.",
  "briefing.compile.cancelled": "The formula-graph compile was stopped: {detail}",
  "briefing.compile.cancelled.bare": "The formula-graph compile was stopped before it finished.",
  "briefing.compileDesc":
    "Building the formula dependency DAG typically takes 30–90 s for a full PHPP workbook (88 s measured on the reference workbook).",
  "briefing.elapsed": "{n}s elapsed — polling every 3 s…",
  "briefing.nodesSoFar": "{n} nodes indexed so far.",
  "briefing.briefingFailed": "Briefing failed:",
  "briefing.fileNotFound": "File not found:",
  "briefing.uploadWorkbook": "Upload a workbook",
  "briefing.graphAria": "Open graph view for {coord}",
  "briefing.loading": "Loading briefing…",
  "table.criterion": "Criterion",
  "table.yourValue": "Your value",
  "table.limit": "Limit",
  "table.margin": "Margin",
  "table.status": "Status",
  "table.source": "Source",

  // ── conversation ─────────────────────────────────────────────────────────
  "conv.inputAria": "Message input",
  "conv.sendAria": "Send message",
  "conv.stopAria": "Stop streaming",
  "conv.placeholderFile":
    "Ask about this workbook… (Enter to send, Shift+Enter for new line)",
  "conv.placeholderNoFile":
    "Ask about Passive House design, BODYE standards, certified components… (Enter to send, Shift+Enter for new line)",
  "conv.send": "Send",
  "conv.jumpToLatest": "Jump to the latest",
  "conv.stop": "Stop",
  "conv.jobQueued": "Queued — your answer will continue in the background.",
  "conv.jobRecovering": "Recovering the answer after reconnecting…",
  "conv.jobCancelled": "The background job was cancelled.",
  "conv.jobFailed": "The background job could not complete.",
  "conv.thinking": "Thinking",
  "conv.howItGotHere": "How this was worked out — {n} tool calls",
  "turn.copy": "Copy",
  "turn.copied": "Copied",
  "turn.copyAria": "Copy this answer to the clipboard",
  "turn.askAgain": "Ask again",
  "turn.askAgainAria": "Ask the same question again",
  "turn.deeper": "Deeper",
  "turn.deeperAria": "Ask the same question again at reasoning level {level}",
  "conv.composing": "Composing answer…",
  "conv.stopped": "Stopped — answer was cut short.",
  "conv.elapsedAria": "Elapsed time",
  "conv.continue": "Continue — run what is pending",
  "conv.errorHeadline": "Something went wrong while answering your question.",
  "conv.evidence": "Evidence ({n})",
  "conv.yourFile": "Your file",
  "conv.bodyEKnowledge": "BODYE knowledge",
  "conv.projectContext": "Project context",
  "conv.disclaimerHint": "Design-stage estimate — not a BODYE certification. Numbers trace to their source.",
  "conv.emptyFile": "Ask anything about this PHPP workbook.",
  "conv.emptyNoFile":
    "Ask anything about Passive House design, the BODYE standard, certified components or built projects — or upload a workbook to ground the answers in your own numbers.",
  "conv.traceClaim": "Every number in the answer traces to its cell or standard.",
  "conv.retryAria": "Retry question",
  "conv.hideFormula": "Hide formula",
  "conv.showFormula": "Show formula",
  "conv.inspectAria": "Inspect {coord}",
  "conv.inspectCellAria": "Open cell {coord}",
  // The two citation markers, and they say deliberately different things.
  // `conv.unverified` is THIS CLIENT's ignorance — an id the server accepted but
  // this view has not been handed, which after D1 is usually a carried ref and
  // therefore a true citation. `conv.citationFabricated` is the PLATFORM's own
  // finding, and it is terminal: brain.py's `_CitationScrub` destroyed the id
  // before the answer left the server, so there is none to name here, and no
  // later event can resolve it. Only the second one is certainly wrong, so only
  // the second one is loud.
  "conv.unverified": "Unverified citation",
  "conv.citationFabricated":
    "Fabricated citation — the model named a source that does not exist, so the platform removed it.",
  "conv.streamFailed": "Stream failed",
  "conv.replayNote":
    "This turn was replayed from a saved conversation — the call is recorded, but its result was not saved and cannot be shown.",
  "conv.unresolvedNote":
    "This turn ended before this call returned a result — it may have been stopped, hit an error, or been cut by a time or round limit.",
  "conv.answersources": "Answer sources",
  "conv.fromFile": "From your workbook",
  "conv.fromPhi": "From BODYE knowledge base",
  "conv.fromProjectContext": "From recorded project context",
  "conv.toolSucceeded": "Tool succeeded",
  "conv.toolFailed": "Tool failed",
  "conv.outcomeNotRecorded": "Outcome not recorded on replay",
  "conv.callDidNotFinish": "Call did not finish",
  "conv.outcomeNotRecordedHelp": "This call ran during a prior turn; the backend persists the call, not its result.",
  "conv.callDidNotFinishHelp": "The turn ended before this call returned a result — it may have been stopped, hit an error, or been cut by a time or round limit.",
  // `read_result` (Wave 2 / T3) — the only tool on the surface that measures
  // nothing. "Re-read", never "Read": a second read_file-shaped line reads as a
  // second measurement, and this one mints no citable id at all.
  "conv.narrateReadResult": "Re-read stored result · {locator}",
  "conv.narrateReadResultFrom":
    "Re-read stored result · {locator} · from character {offset}",
  "stage.reading": "Reading",
  "stage.thinking": "Thinking",
  "stage.working": "Working",
  "stage.answering": "Answering",
  "stage.agentStatus": "Agent status",
  // The review channel (A5). NOT a fifth stage: the four above are things the
  // agent is doing and this is the agent having stopped, so it renders as a badge
  // beside the strip. One key per `ReviewKind`, and the label names the SUBJECT of
  // the stop — a second kind reading "Awaiting your decision" too would be a
  // vocabulary the reader cannot see grow.
  "review.plan": "Plan — awaiting your decision",

  // Plan mode's reviewable card (A4). `review.plan` above is reused as its
  // heading rather than copied — the badge and the card name the same state.
  // `plan.soft` is REQUIRED text, not a caption: what stops a workbook-writing
  // tool is one refusal in the loop's pre-dispatch cascade and nothing else, and
  // a soft mode presented as a hard gate is worse than no mode, because a reader
  // who believes the file is locked stops reading the plan.
  "plan.decide":
    "Approve to run it, or reply with what to change — anything that is not an approval comes back to the model as feedback on this plan, in your own words.",
  "plan.soft":
    "Plan mode is soft. What holds a change back is the platform refusing a workbook-writing tool before it runs, not a lock on the file — and the plan above is a proposal, not a record of anything that happened.",
  "plan.approve": "Approve",

  "knowledgeSave.heading": "Save observed knowledge",
  "knowledgeSave.refresh": "Refresh saved knowledge",
  "knowledgeSave.empty": "No knowledge saves proposed in this conversation.",
  "knowledgeSave.exactText": "Confirming saves exactly the fetched text shown below, not the assistant's summary.",
  "knowledgeSave.notAuthority": "Saved web knowledge is not verified BODYE guidance or certified project evidence.",
  "knowledgeSave.inspect": "Inspect the complete text to be saved",
  "knowledgeSave.truncated": "The fetched page was truncated. Only the complete excerpt shown here will be saved, not the entire page.",
  "knowledgeSave.scope.owner": "Private knowledge for your account",
  "knowledgeSave.scope.project": "Knowledge for project {project}",
  "knowledgeSave.scope.global": "Global knowledge candidate",
  "knowledgeSave.globalCandidate": "Global candidates are not published to other users until an administrator approves them.",
  "knowledgeSave.source": "Source type: {source}",
  "knowledgeSave.retrieved": "Fetched at",
  "knowledgeSave.terms": "Source terms: {terms}",
  "knowledgeSave.hash": "Content fingerprint",
  "knowledgeSave.expires": "Confirmation expires at",
  "knowledgeSave.confirm": "Confirm save",
  "knowledgeSave.cancel": "Cancel save",
  "knowledgeSave.busy": "Updating…",
  "knowledgeSave.loadFailed": "Could not refresh saved knowledge. Retry to see its current state.",
  "knowledgeSave.actionFailed": "The action was not confirmed. Refresh its state before retrying if the connection failed.",
  "knowledgeSave.state.pending": "Awaiting your confirmation — not saved",
  "knowledgeSave.state.confirmed": "Confirmation recorded",
  "knowledgeSave.state.cancelled": "Cancelled — not saved by this request",
  "knowledgeSave.state.expired": "Confirmation expired",
  "knowledgeSave.state.revoked": "Authorization revoked",
  "knowledgeSave.receipt": "Persisted save receipt",
  "knowledgeSave.receiptMissing": "No verified receipt is available. Refresh before relying on this save.",
  "knowledgeSave.sourceId": "Source ID",
  "knowledgeSave.chunkId": "Chunk ID",
  "knowledgeSave.storedStatus": "Stored status: {status}",
  "knowledgeSave.status.candidate": "candidate",
  "knowledgeSave.status.approved": "approved",
  "knowledgeSave.status.rejected": "rejected",
  "knowledgeSave.status.unknown": "unknown",
  "knowledgeSave.created": "New stored source",
  "knowledgeSave.existing": "Existing stored source reused",
  "knowledgeSave.replayed": "Existing confirmation receipt returned; no duplicate save",

  // ── cell inspector ───────────────────────────────────────────────────────
  "inspector.value": "Value",
  "inspector.formula": "Formula",
  "inspector.graphStats": "Graph stats",
  "inspector.derivationChain": "Derivation chain",
  "inspector.depth": "depth:",
  "inspector.truncated": "truncated at depth {n}",
  "inspector.directInputs": "Direct inputs ({n})",
  "inspector.loading": "Loading cell {coord}…",
  "inspector.openGraph": "Open graph view",
  "inspector.close": "Close cell inspector",
  "inspector.inspect": "Inspect {coord}",

  // ── evidence table ───────────────────────────────────────────────────────
  "evidence.other": "Other",
  // A ref with `limit_source: "bodye_constant"`. Its sentence is
  // `publication.limit.bodye_constant`; these are the short forms beside it.
  "evidence.bodyEConstant.section": "Passive House constants",
  "evidence.bodyEConstant.badge": "PH constant",
  "evidence.bodyEConstant.group": "Applied by this platform",
  "table.lane": "Lane",
  "table.label": "Label",
  "table.value": "Value",
  "table.location": "Location",

  // ── graph view ───────────────────────────────────────────────────────────
  "graph.title": "Graph view",
  "graph.dag": "DAG",
  "graph.sankey": "Sankey",
  "graph.empty": "Click a cell in the inspector to load its derivation graph.",
  "graph.loadingDefault": "Loading the default derivation…",
  "graph.nodes": "{n} nodes",
  "graph.edges": "{n} edges",
  "graph.ceiling": "Client ceiling: ~300 nodes — showing derivation path only",
  "graph.truncatedNotice": "Showing the first {shown} of {total} cells — reduce depth for a complete view.",
  "graph.derivationAria": "Derivation graph",
  "graph.sankeyAria": "Annual heating energy balance",
  "graph.close": "Close graph view",
  "graph.showingFirst": "Showing the first {n} of {m} cells — reduce depth for a complete view.",
  "graph.loadingRenderer": "Loading graph renderer…",
  "graph.loadingSankey": "Loading Sankey diagram…",
  "graph.aria": "Derivation graph",

  // ── sankey ───────────────────────────────────────────────────────────────
  "sankey.title": "Energy balance — annual",
  "sankey.loading": "Reading the balance from the workbook…",
  "sankey.losses": "{n} {unit} losses met by",
  "sankey.usableGains": "{n} usable gains",
  "sankey.delivered": "{n} delivered heat",

  // ── tool result views ────────────────────────────────────────────────────
  "tool.writable": "Writable ({n})",
  "tool.refused": "Refused ({n})",
  "tool.changeInstead": "Change this instead",
  "tool.current": "(currently {value})",
  "tool.manual": "manual — not writable by this platform",
  "tool.choices": "{n} choices available (e.g. {list}) via list_component_options",
  "tool.cell": "Cell",
  "tool.contributor": "Contributor",
  "tool.drivingInputs": "Driving inputs",
  "tool.share": "Share",
  "tool.kpi": "KPI",
  "tool.current2": "Current",
  "tool.precision": "Precision",
  "tool.applyWith": "Apply with {tool}",
  "tool.writes": "Writes:",
  "tool.usableOf": "{n} of {m} usable",
  "tool.noContributors": "No contributor table for this KPI.",
  "tool.compliance.verdict.pass": "Passes",
  "tool.compliance.verdict.fail": "Does not pass",
  "tool.compliance.verdict.incomplete": "Incomplete",
  "tool.compliance.binding": "Decided by",
  "tool.compliance.limit": "limit {limit}",
  "tool.compliance.limitsFrom": "limits from {source}",
  "tool.compliance.noCriteria": "No criteria were evaluated.",
  "tool.recalc.kpi": "KPI",
  "tool.recalc.before": "Before",
  "tool.recalc.after": "After",
  "tool.recalc.delta": "Change",
  "tool.recalc.applied": "Applied: {levers}",
  "tool.recalc.noOutputs": "The recalculation returned no KPI values.",
  "tool.recalc.notWritable": "Not written: {levers}. The numbers below do not include them.",
  "tool.recalc.partialWrite": "One write slot did not take. The numbers below are from the slots that did.",
  // ── F5.9: the recalculation verdict, in the reader's language ───────────────
  // Two vocabularies reach this chip: `evaluate_change` sends
  // `verification.status` (`verified` / `no_changes_applied`) and
  // `sweep_changes` sends `recalc_status` (`exact` / `unverified` / `failed` /
  // `broken_by_change`). Both are named here.
  "tool.recalc.verification.verified.label": "verified",
  "tool.recalc.verification.exact.label": "measured",
  "tool.recalc.verification.exact": "LibreOffice recalculated the workbook with this change and read these values back — they are exact.",
  "tool.recalc.verification.no_changes_applied.label": "nothing written",
  "tool.recalc.verification.no_changes_applied": "No lever could be written into the workbook, so nothing was recalculated and no KPI is reported.",
  "tool.recalc.verification.unverified.label": "unverified",
  "tool.recalc.verification.unverified": "Recalculating the UNMODIFIED workbook does not reproduce the values Excel cached in it, so no recalculated KPI can be trusted. No number is reported, because an unverified one would be a guess.",
  "tool.recalc.verification.failed.label": "recalc failed",
  "tool.recalc.verification.failed": "The recalculation did not complete, so there is nothing to report.",
  "tool.recalc.verification.broken_by_change.label": "broke the model",
  "tool.recalc.verification.broken_by_change": "This change broke the workbook's own model — the file itself is fine. Any KPI here would be arithmetic over a broken building, so none is reported.",
  "tool.recalc.verification.unrecognised": "Unrecognised recalculation status \"{status}\" — treated as weaker than verified, because guessing in the reassuring direction is the one mistake this chip must not make.",
  "tool.recalc.verification.checked": "{n} cached KPIs were reproduced.",
  "tool.recalc.verification.verified": "The recalculated copy reproduced its own cached values — these numbers are exact.",
  "tool.recalc.variants": "{n} variants recalculated",
  "tool.recalc.rankedBy": "ranked by {key}",
  "tool.recalc.deadEnd": "Breaks the model — every write slot was tried.",
  "tool.recalc.deadEndUnproven": "Broke the model, and no slot diagnosis was run for it. Re-run it alone before treating it as having no effect.",
  "tool.compliance.unknowns": "{n} criteria could not be read — that is a gap in what was measured, not a failure against the standard.",
  "tool.noPlan": "No plan steps returned.",
  "tool.noOptions": "No usable options.",
  "tool.noKpiReached": "No Passive House KPI is reachable through formula edges from this cell.",
  "tool.currentPick": "Current pick",
  "tool.legalOptions": "Legal options for this cell",
  "tool.monthlySeries": "(monthly series, not a contributor split)",
  "tool.dormantPath": "dormant path",
  "tool.dormantPathHelp": "Every path to this KPI runs through a switched-off calculation term — structurally reachable only.",
  "tool.showing": "(showing {n})",

  // ── read_result (Wave 2 / T3) ────────────────────────────────────────────
  // The counts are a RANGE plus a true total, which is the only honest form
  // here: the executor has the whole stored text open, so it knows both halves.
  // Nothing in this block may be phrased as a measurement.
  "tool.readResult.noIds": "re-read · no new ids",
  "tool.readResult.noIdsTitle":
    "This re-opens the stored text of an earlier tool result. It measures nothing and mints no citable id — cite the ids the original result gave you.",
  "tool.readResult.chars": "Characters {from}–{to} of {total}",
  "tool.readResult.lines": "lines {from}–{to} of {total}",
  "tool.readResult.frameBoundary":
    "This page ends early so a quoted block is not cut in half.",
  "tool.readResult.emptyPage": "This page is empty.",
  "tool.readResult.continues": "Continues at character {next}.",
  "tool.readResult.end": "End of the stored result.",

  // ── trajectory panel (Wave 3 / U8) ───────────────────────────────────────
  // The panel that shows what the turn actually DID: which tool ran, in which
  // round, and how long it took. Every field it renders is already on the wire
  // (`tool_call` carries `round`/`t`; `tool_result` carries `round`/`t`/`ms`/
  // `code`) and is also persisted per turn in `turn_events`.
  "trajectory.title": "Trajectory",
  "trajectory.subtitle": "What ran, in which round, and how long it took.",
  "trajectory.show": "Show trajectory",
  "trajectory.hide": "Hide trajectory",
  "trajectory.toggleAria": "Show or hide the turn trajectory",
  "trajectory.close": "Close trajectory panel",
  "trajectory.loading": "Loading the trace…",
  "trajectory.loadFailed": "Could not load the trace for this turn.",
  // THREE ways a turn has no trace, and they are deliberately three strings.
  // `empty` claims no cause — it is the only honest thing to say when the route
  // returns no events and nothing distinguishes "aged out" from "never written".
  // The other two are for when the cause IS known, and must not be used to guess:
  // saying "logging is off" about a pruned turn would be a fabricated diagnosis
  // of the exact kind the citation scrub exists to prevent.
  "trajectory.empty": "No trace was recorded for this turn.",
  "trajectory.expired":
    "The step-by-step trace of this turn is no longer stored. The answer and its evidence are unaffected.",
  // Parameterised, not hard-coded: retention is configurable
  // (`PLATFORM_TURN_EVENTS_MAX_TURNS`, `PLATFORM_TURN_EVENTS_MAX_AGE_DAYS`; defaults 100
  // and 90), so a literal "100 turns / 90 days" would be a claim about somebody
  // else's deployment. Render it only beside a number the server stated.
  "trajectory.retentionPolicy":
    "Traces are kept for the {turns} most recent turns of a conversation, and for {days} days.",
  "trajectory.loggingOff":
    "Turn logging is switched off on this server, so no trace was saved for this turn. The answer and its evidence are unaffected.",
  "trajectory.round": "Round {n}",
  "trajectory.roundOneCall": "1 call",
  "trajectory.roundManyCalls": "{n} calls",
  // "Own" is the load-bearing word: `ms` is this one call's wall clock, not the
  // round's and not the turn's. It is also OPTIONAL on the wire — omitted when
  // the producer had none — so a row with no `ms` needs a string that does not
  // read as "0 ms".
  "trajectory.durationMs": "{ms} ms",
  "trajectory.durationS": "{s} s",
  "trajectory.durationLabel": "This call's own wall-clock duration — not the round's.",
  "trajectory.durationUnknown": "duration not recorded",

  // ── integrity chips (Wave 3 / U8) ────────────────────────────────────────
  // The four counters `/ops/turns` already publishes per turn. Each label is a
  // bare noun phrase so the count renders beside it — singular/plural agreement
  // for two languages inside one string is a trap, and `integrity.chipAria`
  // carries the count for assistive tech instead.
  "integrity.title": "Integrity",
  "integrity.clean": "No integrity flags on this turn.",
  "integrity.chipAria": "{label}: {n}",
  // ── F5.9: WHICH sentences the mismatch counter is counting ──────────────────
  "integrity.mismatchDetails": "Show which figures",
  "integrity.mismatchDetailsHide": "Hide",
  "integrity.mismatchRow": "The answer said {figure}, citing {label}, which holds {value}.",
  "integrity.mismatchRowBare": "The answer said {figure}, citing [{ref}], which holds {value}.",
  "integrity.mismatchCapped": "The server records at most 8; this turn had {n}.",
  "integrity.mismatchTitle": "Figures that contradict the evidence cited for them",
  "integrity.citationValueMismatches": "Citation value mismatches",
  "integrity.citationValueMismatchesTitle":
    "A figure in the answer does not match the value of the reference it cites. The reference exists — the number leaning on it disagrees with it.",
  // Says the same thing as `conv.citationFabricated`, which marks ONE such
  // bracket inline; this is the count of them. Keep the two in step: a reader
  // who sees “removed it” on the marker and something else on the chip learns
  // that one of the two is guessing.
  "integrity.unresolvedCitations": "Unresolved citations",
  "integrity.unresolvedCitationsTitle":
    "The model named a source that does not exist, so the platform removed it before the answer was sent.",
  "integrity.toolFailures": "Tool failures",
  "integrity.toolFailuresTitle":
    "Tool calls that ran and returned an error during this turn.",
  "integrity.refusedCalls": "Refused calls",
  "integrity.refusedCallsTitle":
    "Calls the platform declined instead of running — a bad or unseen argument, a dead end, or arguments it could not read.",

  // ── the three cards added 2026-09-01: `cells`, `passages`, `findings` ──
  // They take 7 of the 19 tools that reached the reader as raw JSON.
  // `tool.count.*` is shared by all three: a list that is a SAMPLE has to
  // say so, and two of its producers cannot say it themselves —
  // `get_node_neighbors` drops its truncation flag past the collapsed
  // line, and `locate_concept` has no truncation flag at all.
  "tool.cells.coordinate": "Cell",
  "tool.cells.value": "Value",
  "tool.cells.label": "Label",
  "tool.cells.sheet": "Sheet",
  "tool.cells.formula": "Formula",
  "tool.cells.namedRange": "Named range",
  "tool.cells.taxonomy": "Kind",
  "tool.cells.reachesKpi": "Reaches a KPI",
  "tool.cells.switchedOffBy": "Switched off by",
  "tool.findings.crashedCells": "Crashed cells",
  "tool.findings.unresolvedNames": "Unresolved names",
  "tool.cells.center": "Centred on {coord}",
  "tool.cells.direction": "direction {dir}",
  "tool.cells.depth": "depth {n}",
  "tool.cells.edges": "{n} links between these cells — this table lists the cells, not the topology",
  "tool.cells.none": "No cells returned.",
  "tool.cells.yes": "yes",
  "tool.count.returned": "showing {n}",
  "tool.count.of": "of {n} found",
  "tool.count.shownOnly": "{n} shown — this tool does not report how many exist",
  "tool.count.shownOnlyTitle": "Its hit count is the length of the list you are looking at, not the number of matches in the workbook.",
  "tool.count.truncated": "cut short",
  "tool.count.truncatedTitle": "The answer is partial: the tool stopped before the end.",
  "tool.count.scanned": "{n} scanned",
  "tool.count.scanCapped": "scan hit its cap",
  "tool.count.reached": "{n} reached",
  "tool.passages.query": "Searched: {q}",
  "tool.passages.none": "No passages.",
  "tool.passages.score": "score {n}",
  "tool.passages.licence": "Licence",
  "tool.passages.grounding.grounded": "grounded",
  "tool.passages.grounding.weak": "weakly grounded",
  "tool.passages.grounding.none": "not grounded",
  "tool.passages.grounding.unavailable": "corpus unavailable",
  "tool.passages.grounding.groundedTitle": "The corpus answered this question well.",
  "tool.passages.grounding.weakTitle": "The corpus returned something, but it may not answer the question. Read the passages before relying on them.",
  "tool.passages.grounding.noneTitle": "Nothing in the corpus answers this. Do not treat the passages below as a source.",
  "tool.passages.grounding.unavailableTitle": "The corpus could not be read, so nothing here is grounded in it.",
  "tool.findings.aboutTheFile": "These are defects in the workbook itself. No standard is involved and none of this says the building fails.",
  "tool.findings.verdict.problems": "problems found",
  "tool.findings.verdict.dormant": "sound, with switched-off terms",
  "tool.findings.verdict.sound": "sound",
  "tool.findings.cycles": "{n} circular references",
  "tool.findings.crashed": "{n} crashed cells",
  "tool.findings.unresolved": "{n} unresolved names",
  "tool.findings.dormant": "{n} switched-off terms",
  "tool.findings.none": "No rule findings.",
  "tool.findings.fix": "Suggested fix",
  "tool.findings.detected": "found {v}",
  "tool.findings.expected": "expected {v}",
  "tool.findings.confidence": "confidence {v}",

  // ── five required fields no view drew (2026-09-01) ──
  // `ranked_by_u` and `breaking_slots` had ZERO hits in web/src. The
  // second is the one that matters: CLAUDE.md records `Variants!G614`
  // as a write slot that made PER "improve" by -99.06, and that number
  // reached three real answers before anyone noticed.
  "tool.recalc.breakingSlots": "Write slot {slots} breaks this workbook and was left unchanged. The numbers below were measured without it.",
  "tool.options.breakingSlots": "Write slot {slots} is known to break this workbook. A component written there returns numbers that are not this building.",
  "tool.options.rankedBy": "Ranked by U-value — the order the model was given, and until now the only one it had.",
  "tool.options.col.value": "Component",
  "tool.options.col.uf": "Uf",
  "tool.options.col.ug": "Ug",
  "tool.options.col.g": "g",
  "tool.options.col.hr_efficiency": "HR eff.",
  "tool.options.col.electric_w_per_m3h": "W/(m³/h)",

  // ── the plan switch (2026-09-01) ──
  // "Show me the change first" is the reader's sentence about their own
  // situation; "plan mode" is ours. MEASURED, not "made" or "written":
  // all three gated tools write to a COPY, and a reader told their file
  // was about to be modified would be told something false.
  // No `plan.toggleAria` — an aria-label OVERRIDES the visible text, and a
  // 20-word one breaks the getByRole("switch", { name }) lookup that
  // proves a screen-reader user can reach the control at all.
  "plan.toggle": "Show me the change first",
  "plan.toggleHelp":
    "Before it measures a change, the assistant is asked to write down what it would try — which value, what it expects, and what would make it wrong — and it cannot measure a change until you approve. Questions that only read the workbook are unaffected. Your file is not modified either way: a change is measured on a copy. This switch is independent of Web search.",
  "plan.waiting": "A plan is waiting for your decision — approve it, or say what to change.",
  "plan.on":
    "On for this conversation — nothing will be measured until you approve it.",
  "conv.effortTitle": "Reasoning effort (off, low, high, max)",
  "conv.effortAria": "Reasoning effort",
  "conv.webSearchLabel": "Web search: {state}",
  "conv.webSearchStateOn": "ON",
  "conv.webSearchStateOff": "OFF",
  "conv.webSearchTitle": "Allow the assistant to search, open and research external web sources. This is independent of plan mode.",
  "conv.webSearchAria": "Web search",

  // ── saving an answer (2026-09-01) ──
  // The disclaimer is repeated here rather than read from the turn: the
  // file leaves the building, and a document whose disclaimer depended on
  // a field being present would lose it exactly when a corpus-only answer
  // carried none. `toolkit.DISCLAIMER` is the same sentence; a test pins
  // that they agree.
  "export.save": "Save this answer",
  "export.saveTitle":
    "A self-contained HTML file: the answer, every citation resolved to the same number you see here, and the evidence table with its ref ids.",
  "export.evidence": "Evidence",
  "export.turn": "Turn",
  "export.lanes": "Answered from",
  "export.col.lane": "Lane",
  "export.col.label": "What",
  "export.col.value": "Value",
  "export.col.where": "Where",
  "export.col.refId": "Ref id",
  "export.disclaimer":
    "Design-stage estimate from the uploaded workbook — not a Passive House certification.",
  "export.docTitle": "Passive House Copilot answer",

  // ── the improved workbook (2026-09-01) ──
  // `workbook.intact` carries a MEASURED count from the server, not a
  // promise: it is the difference between a file a consultant can put in
  // front of a client and one they cannot. The evaluator's own copy —
  // the obvious thing to hand over — drops 321 of 551 parts.
  "workbook.build": "Download this workbook",
  "workbook.building": "Building your workbook…",
  "workbook.buildTitle":
    "Your own file with this change applied. It takes a moment: the change is written the same way it was measured.",
  "workbook.download": "Download {name}",
  "workbook.intact":
    "{copied} of {total} parts are byte-identical to the file you uploaded — every chart, drawing and print layout.",
  "workbook.recalcOnOpen":
    "Only input cells were written, so your own spreadsheet computes the results. Excel does it when the file opens; LibreOffice does NOT — press Ctrl+Shift+F9, or set Tools > Options > Calc > Formula > Recalculation on File Load to \"Always recalculate\".",

  // ── `run`: work that has started, which is not an answer (2026-09-01) ──
  // `tool.run.excluded` is SHOWN and not hidden: two of those levers change
  // which standard the building is judged against, and a consultant wants
  // to see without asking that the platform did not consider relabelling
  // their building.
  "tool.run.state.started": "started",
  "tool.run.state.running": "running",
  "tool.run.state.done": "finished",
  "tool.run.state.failed": "did not finish",
  "tool.card.fallback": "This result could not be drawn as a card. The tool's own output is below, unchanged.",
  "tool.findings.severity.high": "HIGH",
  "tool.findings.severity.medium": "MEDIUM",
  "tool.findings.severity.low": "LOW",
  "tool.count.shownOf": "showing {n} of {total}",
  "tool.run.target": "{kpi} under {limit}",
  "tool.run.willMeasure": "Will measure {n} levers, one exact recalculation each:",
  "tool.run.excluded": "Not considered, and why:",
  "export.disclaimerCorpus":
    "Answered from the Passive House knowledge corpus — no workbook was opened for this, and this is not a Passive House certification.",
  "export.disclaimerProjectContext":
    "Includes recorded project context with its author and time period; these statements are not independently verified technical evidence or a Passive House certification.",
  "export.disclaimerBodyEConstant":
    "Includes a Passive House constant applied by this platform where the workbook states no limit — not from this workbook, not a citation of the standard, and not a Passive House certification.",
  "export.turnLocal": "Turn (local id, not recorded server-side)",
  "export.thread": "Thread",
  // ── F5.4: the last strings that were still English (or Spanish) whatever the
  //         reader had chosen. Found by `i18n-coverage.test.ts`, which reads
  //         these files as source and fails on a literal in a user-visible slot.
  // ── F5.4: the fifteen narration arms that predated `useI18n`, plus
  //         `narrateToolResult`. These strings are PANEL TITLES and the rail's
  //         accessible names, so they are what a screen reader announces.
  "conv.narrateReadFile": "Read workbook",
  "conv.narrateExplainNumber": "Explain {coord}",
  "conv.narrateExplainNumberDepth": "Explain {coord} · depth {depth}",
  "conv.narrateExplainNumberCell": "cell",
  "conv.narrateFindLevers": "Find levers for {kpi}",
  "conv.narrateFindLeversBare": "KPI",
  "conv.narrateAuditFile": "Audit workbook",
  "conv.narrateCheckCompliance": "Check PH criteria",
  "conv.narrateEvaluateChange": "Evaluate change · {levers}",
  "conv.narrateEvaluateChangeBare": "Evaluate change",
  "conv.narrateSweepOne": "Measure 1 what-if",
  "conv.narrateSweepMany": "Measure {n} what-ifs",
  "conv.narrateSweepSeveral": "Measure several what-ifs",
  "conv.narrateFindCells": "Find cells · {filter}",
  "conv.narrateFindCellsBare": "Find cells",
  "conv.narrateLocateConcept": "Locate \"{query}\" in the workbook",
  "conv.narrateReviewCertification": "Review certifier evidence",
  "conv.narrateCompareFiles": "Compare files",
  "conv.narrateSearchKnowledge": "Search BODYE knowledge base · \"{query}\"",
  "conv.narrateSearchKnowledgeBare": "Search BODYE knowledge base",
  "conv.narrateLookupReference": "Lookup {dataset}",
  "conv.narrateLookupReferenceQuery": "Lookup {dataset} · \"{query}\"",
  "conv.narrateLookupReferenceBare": "reference data",
  "conv.narrateExportAnswer": "Export answer",
  "conv.narrateRemember": "Update memory",
  "conv.narrateResultFailed": "{name} failed: {error}",
  "conv.narrateResultUnknownError": "unknown error",
  "conv.narrateResultKeys": "{name} returned {{keys}…}",
  "conv.narrateResultDone": "{name} completed",
  "ask.example1": "What is EnerPHit and how does it differ from Passive House?",
  "ask.example2": "How do I achieve n50 ≤ 0.6 in modular timber construction?",
  "ask.example3": "Which certified windows have the lowest Uw?",
  "ask.example4": "What are the Passive House criteria for a warm-temperate climate?",
  "briefing.q.kpiFail": "Why is {label} {value} against the {limit} limit? What are the main contributors?",
  "briefing.q.kpiFix": "What changes would bring {label} into compliance?",
  "briefing.q.unresolved": "The file has {n} unresolved references — which cells are affected and do they impact KPIs?",
  "briefing.q.cycles": "There are {n} circular references in the workbook. Which KPIs do they affect?",
  "briefing.q.crashed": "{n} cells have error values (#REF!, #DIV/0!, etc.). Which are in the KPI calculation chain?",
  "briefing.q.compliant": "Am I compliant with Passive House Classic criteria? Show me the Verification sheet summary.",
  "briefing.q.audit": "Audit the workbook — are there any suspicious hardcoded values or inconsistencies?",
  "briefing.q.derivation": "Show me the derivation chain for the heating demand cell.",
  "briefing.q.unknownValue": "unknown",
  // ── F5.8: two cards for three tools that reached the reader as raw JSON ─────
  "tool.generic.clipped": "Showing the first {shown} of {total} characters. This payload has no card; the whole of it is in the answer's evidence.",
  "tool.submission.title": "Would a certifier accept this evidence?",
  "tool.submission.evidenced": "evidenced",
  "tool.submission.defaulted": "template default",
  "tool.submission.missing": "missing",
  "tool.submission.not_evaluable_by_platform": "not evaluable here",
  "tool.submission.notEvaluableNote": "Not a gap this platform can close: there is no certifier-accepted solver for it here.",
  "tool.submission.claimed": "Class claimed: {cls}",
  "tool.submission.criteria": "Judged against {version}",
  "tool.submission.source": "Source: {source}",
  "tool.submission.noRequirements": "No requirement was evaluated.",
  "briefing.compile.stuck": "This compile has been running {s} s past the point where anything should still be running, and nothing has cancelled it. It is holding the workbook lane; the backend has to be restarted to clear it. {detail}",
  "briefing.compile.stuck.bare": "This compile has been running {s} s past the point where anything should still be running, and nothing has cancelled it. It is holding the workbook lane; the backend has to be restarted to clear it.",
  "a11y.loading": "Loading",
  "brand.tagline": "Passive House analysis",
  "a11y.kpiTable": "PHPP KPIs",
  "a11y.kpisReached": "KPIs reached by this change",
  "briefing.loadFailed": "Failed to load briefing",
  "briefing.compileFailed": "Graph compile failed.",
  "briefing.queueFailed": "Could not queue a compile.",
  "briefing.compileTimeout": "Graph compile did not finish within {s} s. The workbook may be unusually large, or something went wrong.",
  "cell.loadFailed": "Failed to load cell",
  "graph.noSeed": "No KPI coordinate available to seed the graph.",
  "graph.seedFailed": "Failed to load the default graph.",
  "sidebar.newConversationLabel": "New conversation",
  "sidebar.noneYet": "None yet.",
  "sidebar.renameProjectFailed": "Could not rename the project.",
  "precision.exact": "exact edge",
  "precision.exactTitle": "Reached via a direct formula edge in the workbook's own graph — a proof.",
  "precision.table": "table-derived",
  "precision.tableTitle": "Reached via a collapsed table range, not a direct formula edge — a membership claim, not a proof.",
  "precision.joined": "join-derived",
  "precision.joinedTitle": "Reached through a value-mediated lookup. It holds only under the values it was resolved with — the weakest of the three claims.",
  "precision.unknownTitle": "Unrecognised precision \"{precision}\" — treated as a weaker-than-exact claim.",
};

const es: Record<string, string> = {
  "publication.label": "Publicación de afirmaciones materiales",
  "publication.validated": "Afirmaciones materiales comprobadas",
  "publication.partial": "Comprobación parcial",
  "publication.blocked": "Afirmaciones materiales retenidas",
  "publication.unverified": "Sin validación material",
  "publication.legacy": "No consta validación de afirmaciones materiales",
  "publication.invalid": "Falló la comprobación de integridad de la publicación",
  "publication.withheld": "Esta respuesta se ha retenido porque su registro de publicación no es consistente. Recarga la conversación o pregunta de nuevo; no te bases en la respuesta afectada.",
  "publication.scope": "La comprobación abarca las afirmaciones publicadas y su vinculación con las fuentes, no todas las interpretaciones. No certifica el edificio ni la exactitud científica de una fuente.",
  "publication.details": "Procedencia y limitaciones de las afirmaciones",
  "publication.historical": "Registro histórico de la publicación. No confirma que el libro o las fuentes sigan sin cambios hoy.",
  "publication.hash": "SHA-256 de la publicación",
  "publication.unresolved": "Obligación sin resolver",
  "publication.derivation": "Derivación registrada",
  "publication.authority.workbook_cached": "Valor almacenado del libro",
  "publication.authority.workbook_recalculated": "Valor recalculado del libro",
  "publication.authority.derived": "Resultado derivado",
  "publication.authority.structured_reference": "Datos de referencia estructurados",
  "publication.authority.source_quotation": "Cita atribuida a una fuente",
  "publication.authority.supplied_input": "Dato aportado por el usuario",
  "publication.authority.recorded_project_statement": "Declaración registrada del proyecto",
  "publication.limit.bodye_constant": "Constante Passivhaus aplicada por la plataforma — no procede de este libro ni es una cita de la norma",
  "publication.limit.workbook": "Límite leído de la celda de criterios del propio libro",
  "publication.limit.exactness": "Exactitud del límite",
  "publication.context.file_id": "Libro",
  "publication.context.workbook_hash": "SHA-256 del libro",
  "publication.context.scenario_id": "Escenario",
  "publication.context.scenario_ids": "Escenarios",
  "publication.context.calculation_id": "Cálculo",
  "publication.context.calculation_version": "Versión del cálculo",
  // ── common ───────────────────────────────────────────────────────────────
  "common.cancel": "Cancelar",
  "common.close": "Cerrar",
  "common.delete": "Borrar",
  "common.retry": "Reintentar",
  "common.loading": "Cargando…",
  "common.pass": "Cumple",
  "common.fail": "No cumple",
  "common.unknown": "Desconocido",
  "common.noLimit": "Sin límite",
  "common.notComputed": "No calculado",

  // ── navigation / shell ───────────────────────────────────────────────────
  "nav.briefing": "Informe",
  "nav.conversation": "Conversación",
  "nav.graph": "Vista de grafo",
  "nav.fileGraphReady": "Grafo del archivo listo",
  "nav.fileGraphCompiling": "Compilando el grafo del archivo",
  "nav.fileGraphUnavailable": "Estado del archivo no disponible",
  "nav.compiling": "compilando…",
  "compile.reading": "Leyendo el workbook",
  "compile.graph": "Compilando el grafo de dependencias",
  "compile.knowledge": "Leyendo el vocabulario",
  "compile.validations": "Comprobando las reglas del propio workbook",
  "compile.saving": "Guardándolo para la próxima vez",
  "nav.queued": "esperando para compilar",
  "nav.statusUnavailable": "estado no disponible",
  "shell.sidebarNav": "Proyectos y conversaciones",
  "shell.openSidebar": "Abrir proyectos y conversaciones",
  "shell.mainContent": "Contenido principal",
  "shell.backendStatus": "Estado del backend",
  "shell.surfaces": "Superficies",
  "shell.noWorkbook": "Sin workbook adjunto",
  "cmd.open": "Buscar y comandos",
  "cmd.shortcutHint": "Buscar",
  "cmd.placeholder": "Busca superficies, conversaciones y acciones…",
  "cmd.empty": "Nada coincide.",
  "cmd.results": "Resultados",
  "cmd.groupSurfaces": "Superficies",
  "cmd.groupThreads": "Conversaciones",
  "cmd.groupActions": "Acciones",
  "cmd.needsWorkbook": "necesita un workbook",
  "cmd.close": "Cerrar la paleta de comandos",
  "cmd.cycleTheme": "Cambiar tema",
  "footer.connecting": "Conectando con el backend…",
  "footer.corpus": "{components} componentes · {buildings} edificios · {climates} climas",
  "theme.dark": "Tema oscuro",
  "theme.light": "Tema claro",
  "theme.system": "Tema del sistema",
  "theme.change": "{label} — clic para cambiar",

  // ── welcome ──────────────────────────────────────────────────────────────
  "welcome.uploadTitle": "Sube un workbook PHPP",
  "welcome.uploadDesc":
    "Pregunta lo que quieras. Cada número de la respuesta traza hasta su celda en tu workbook, o hasta la norma BODYE de la que procede.",
  "welcome.uploadBullet1": "Informe autogenerado desde el grafo del workbook — sin LLM, sin suposiciones",
  "welcome.uploadBullet2": "Preguntas sugeridas derivadas de los fallos reales de tu archivo",
  "welcome.uploadBullet3": "Cada número lleva su etiqueta de origen: archivo · exacto, archivo · en caché, ref. BODYE",
  "welcome.uploadBullet4": "Haz clic en cualquier número para abrir su cadena de derivación",
  "welcome.askTitle": "Pregunta sin workbook",
  "welcome.askDesc":
    "Pregunta sobre diseño Passive House, la norma BODYE, componentes certificados o edificios construidos — con la base de conocimiento BODYE y los datasets de referencia, sin necesidad de archivo.",
  "welcome.or": "O",
  "welcome.credential": "{components} componentes certificados · {buildings} edificios construidos · {climates} climas",

  // ── upload ───────────────────────────────────────────────────────────────
  "upload.aria": "Subir workbook PHPP — arrastra y suelta o haz clic para elegir",
  "upload.drop": "Suelta aquí tu workbook PHPP",
  "upload.click": "o haz clic para elegir — .xlsx, .xlsm, .xls",
  "upload.privacy": "Cada número de la respuesta traza hasta su celda. Tus datos no salen del workbook.",
  "upload.uploading": "Subiendo…",
  "upload.compileNote":
    "La compilación del grafo suele tardar 30–90 s en un workbook PHPP completo (88 s medidos en el workbook de referencia).",
  "upload.onlySupported": "Solo se admiten workbooks PHPP .xlsx, .xlsm y .xls.",
  "upload.sheetsTitle": "{n} hojas leídas",
  "upload.sheetsOne": "1 hoja leída",
  "upload.sheetsSample": "Mostrando las primeras {shown} de {total}.",
  "inspector.inputsSample": "Mostrando {shown} de {total}.",
  "inspector.truncatedAt": "Recortado desde la profundidad {depth}: {shown} de {total}",
  "upload.sheetsHelp": "Nombra cualquiera de ellas en una pregunta para apuntar a esa hoja.",
  "upload.sheetsUnreadable": "No se han podido leer los nombres de hoja de este archivo.",
  "upload.progress": "Progreso de subida: {pct}%",
  "upload.progressUnknown": "Subiendo {name} — el navegador no puede informar del progreso de esta transferencia",
  "ingest.uploadingUnknownAria": "Subiendo {name}",
  "upload.piiOne": "1 nombre redactado del archivo.",
  "upload.piiMany": "{n} nombres redactados del archivo.",
  "upload.replace": "Cambiar",
  "upload.replaceAria": "Cambiar el workbook adjunto",
  // ── P3 ingesta ──────────────────────────────────────────────────────────────
  "ingest.dropAnywhere": "Suéltalo donde quieras",
  "ingest.uploadingAria": "Subiendo {name} — {pct}% completado",
  "ingest.oneAtATime": "Un workbook cada vez. Espera a que termine la subida en curso.",
  "ingest.failed": "La subida ha fallado.",
  "ingest.dismiss": "Descartar este mensaje",
  "ingest.pasted": "Workbook pegado",
  // ── P4 raíl ─────────────────────────────────────────────────────────────────
  // ── narración de las doce herramientas que imprimían JSON crudo ─────────────
  "conv.narrateKpiBreakdown": "Desglosar {kpi}",
  "conv.narrateKpiBreakdownBare": "Desglosar el KPI",
  "conv.narrateTraceImpact": "Trazar a qué afecta {target}",
  "conv.narrateTraceImpactBare": "Trazar el impacto",
  "conv.narrateChangePlan": "Planificar un cambio · {intent}",
  "conv.narrateComponentOptions": "Opciones certificadas para {lever}",
  "conv.narrateComponentOptionsBare": "Opciones de componente certificadas",
  "conv.narrateAnchorQuantity": "Anclar {quantity} al workbook",
  "conv.narrateSearchDesign": "Buscar diseños para {kpi}",
  "conv.narrateNodeNeighbors": "Vecinos de {node}",
  "conv.narratePhMetric": "Calcular {metric}",
  "conv.narrateThermalBridge": "Puente térmico {junction}",
  "conv.narrateSearchNodes": "Buscar en el grafo · \"{query}\"",
  "conv.narrateTraceCell": "Trazar {coord}",
  "conv.narrateProposeChange": "Proponer {action} · {target}",
  // ── P6 turno en vivo ────────────────────────────────────────────────────────
  "trajectory.roundSpanLabel": "Cuánto abarcan las filas de esta ronda — no su suma: el bucle lanza las llamadas de una ronda en paralelo",
  "live.working": "Trabajando",
  "live.aria": "Respuesta en curso — {stage}, {seconds} segundos transcurridos",
  "live.goTo": "Ir a la respuesta en curso",
  "live.stopAria": "Detener la respuesta en curso",
  // ── P/2026 tira del raíl ────────────────────────────────────────────────────
  "rail.resizeAria": "Redimensionar el panel lateral",
  "rail.resizeValue": "El panel lateral ocupa el {pct}% del ancho",
  "rail.stripAria": "Panel lateral",
  "rail.slot.cell": "Mostrar el inspector de celda: {name}",
  "rail.slot.tool": "Mostrar el resultado de herramienta: {name}",
  "rail.slotCellEmpty": "Aún no hay ninguna celda abierta — pulsa una coordenada en una respuesta",
  "rail.slotToolEmpty": "Aún no hay resultado abierto — ábrelo desde una tarjeta de herramienta",
  "rail.close": "Cerrar el panel",
  "rail.open": "Abrir junto a la respuesta",


  // ── sidebar / history ────────────────────────────────────────────────────
  "sidebar.history": "Historial",
  "sidebar.projects": "Proyectos",
  "sidebar.loose": "Conversaciones sueltas",
  "sidebar.projectUnavailable": "Proyecto no disponible",
  "sidebar.newConversation": "Nueva conversación",
  "sidebar.newInProject": "Nueva en este proyecto",
  "sidebar.attachHint": "Adjunta un PHPP para empezar un proyecto.",
  "sidebar.noThreads": "Sin conversaciones todavía.",
  "sidebar.noLoose": "Sin conversaciones sueltas.",
  "sidebar.untitled": "Sin título",
  "sidebar.deleteThreadTitle": "Borrar conversación",
  "sidebar.deleteThreadMsg": "¿Borrar «{title}»? Se borran también sus mensajes.",
  "sidebar.deleteProjectTitle": "Borrar proyecto",
  "sidebar.deleteProjectMsg": "¿Borrar «{title}»? Sus conversaciones NO se borran — quedan sueltas, sin proyecto.",
  "sidebar.renameProject": "Nuevo nombre de proyecto",
  "sidebar.renameThread": "Nuevo título",
  "sidebar.deleteAria": "Borrar {title}",
  "sidebar.loadError": "No se pudo cargar todo el historial.",
  "sidebar.renameHint": "{name} · doble clic para renombrar",
  "sidebar.expand": "Expandir {name}",
  "sidebar.collapse": "Contraer {name}",
  "sidebar.closePanel": "Cerrar panel",
  "sidebar.title": "Proyectos y conversaciones",
  "sidebar.openTitle": "Abrir proyectos y conversaciones",
  "sidebar.dismiss": "Descartar aviso",
  "sidebar.backgroundRunningOne": "1 conversación sigue respondiendo en segundo plano.",
  "sidebar.backgroundRunningMany": "{n} conversaciones siguen respondiendo en segundo plano.",
  "sidebar.backgroundReadyOne": "Una conversación en segundo plano tiene una respuesta nueva.",
  "sidebar.backgroundReadyMany": "{n} conversaciones en segundo plano tienen respuestas nuevas.",
  "sidebar.backgroundOpen": "Abrir la respuesta nueva",
  "sidebar.joinedProject": "Ya tenías un proyecto para «{name}» — esta conversación se une a él.",
  // ── búsqueda de conversaciones (ConversationList.tsx) ────────────────────
  "sidebar.searchPlaceholder": "Buscar…",
  "sidebar.searchAria": "Buscar conversaciones por título",
  "sidebar.searchClear": "Limpiar la búsqueda",
  "sidebar.searchBusy": "Buscando…",
  "sidebar.searchNone": "Ningún título de conversación contiene «{q}».",
  "sidebar.searchOne": "1 coincidencia — buscada en todas tus conversaciones.",
  "sidebar.searchMany": "{n} coincidencias — buscadas en todas tus conversaciones.",
  "sidebar.searchManyAtCap":
    "{n}+ coincidencias — se muestran las primeras {n}. Afina la búsqueda para ver el resto.",
  "sidebar.searchFailed": "La búsqueda falló. No se muestra nada, en vez de una lista obsoleta.",
  "time.now": "ahora",
  "time.min": "{n} min",
  "time.hour": "{n} h",
  "time.day": "{n} d",
  "time.date": "{date}",

  // ── briefing ─────────────────────────────────────────────────────────────
  "briefing.kpis": "KPIs de verificación",
  "briefing.integrity": "Integridad del workbook",
  "briefing.questions": "Preguntas sobre este archivo",
  "briefing.derivedFrom": "derivadas de {n} KPI{s} no conformes",
  "briefing.cycles": "Ciclos",
  "briefing.crashed": "Celdas con error",
  "briefing.unresolved": "Referencias sin resolver",
  "briefing.noKpis": "No se extrajeron KPIs.",
  "briefing.kpiTableAria": "Indicadores del workbook (desplazable en horizontal)",
  "briefing.compiling": "Compilando el grafo de fórmulas de {name}",
  "briefing.queued": "Esperando para compilar {name}",
  "briefing.queuedDesc":
    "Se está compilando otro libro. Este despliegue compila de uno en uno, así que el tuyo empieza en cuanto termine ese.",
  "briefing.compile.failed": "La compilación del grafo de fórmulas falló: {detail}",
  "briefing.compile.failed.bare": "La compilación del grafo de fórmulas falló en el servidor.",
  "briefing.compile.cancelled": "La compilación del grafo de fórmulas se detuvo: {detail}",
  "briefing.compile.cancelled.bare": "La compilación del grafo de fórmulas se detuvo antes de terminar.",
  "briefing.compileDesc":
    "Construir el DAG de dependencias de fórmulas suele tardar 30–90 s en un workbook PHPP completo (88 s medidos en el workbook de referencia).",
  "briefing.elapsed": "{n}s transcurridos — consultando cada 3 s…",
  "briefing.nodesSoFar": "{n} nodos indexados hasta ahora.",
  "briefing.briefingFailed": "Fallo en el informe:",
  "briefing.fileNotFound": "Archivo no encontrado:",
  "briefing.uploadWorkbook": "Sube un workbook",
  "briefing.graphAria": "Abrir vista de grafo de {coord}",
  "briefing.loading": "Cargando el informe…",
  "table.criterion": "Criterio",
  "table.yourValue": "Tu valor",
  "table.limit": "Límite",
  "table.margin": "Margen",
  "table.status": "Estado",
  "table.source": "Fuente",

  // ── conversation ─────────────────────────────────────────────────────────
  "conv.inputAria": "Entrada de mensaje",
  "conv.sendAria": "Enviar mensaje",
  "conv.stopAria": "Detener transmisión",
  "conv.placeholderFile":
    "Pregunta sobre este workbook… (Enter para enviar, Shift+Enter para nueva línea)",
  "conv.placeholderNoFile":
    "Pregunta sobre diseño Passive House, normas BODYE, componentes certificados… (Enter para enviar, Shift+Enter para nueva línea)",
  "conv.send": "Enviar",
  "conv.jumpToLatest": "Ir a lo último",
  "conv.stop": "Detener",
  "conv.jobQueued": "En cola — la respuesta continuará en segundo plano.",
  "conv.jobRecovering": "Recuperando la respuesta tras reconectar…",
  "conv.jobCancelled": "El trabajo en segundo plano se ha cancelado.",
  "conv.jobFailed": "El trabajo en segundo plano no ha podido terminar.",
  "conv.thinking": "Pensando",
  "conv.howItGotHere": "Cómo se ha obtenido — {n} llamadas a herramientas",
  "turn.copy": "Copiar",
  "turn.copied": "Copiado",
  "turn.copyAria": "Copiar esta respuesta al portapapeles",
  "turn.askAgain": "Preguntar otra vez",
  "turn.askAgainAria": "Volver a hacer la misma pregunta",
  "turn.deeper": "Más a fondo",
  "turn.deeperAria": "Volver a preguntar lo mismo con nivel de razonamiento {level}",
  "conv.composing": "Redactando la respuesta…",
  "conv.stopped": "Detenido — la respuesta se cortó.",
  "conv.elapsedAria": "Tiempo transcurrido",
  "conv.continue": "Continuar — ejecutar lo pendiente",
  "conv.errorHeadline": "Algo falló al responder tu pregunta.",
  "conv.evidence": "Evidencia ({n})",
  "conv.yourFile": "Tu archivo",
  "conv.bodyEKnowledge": "Conocimiento BODYE",
  "conv.projectContext": "Contexto del proyecto",
  "conv.disclaimerHint": "Estimación en fase de diseño — no es una certificación BODYE. Los números trazan hasta su origen.",
  "conv.emptyFile": "Pregunta lo que quieras sobre este workbook PHPP.",
  "conv.emptyNoFile":
    "Pregunta sobre diseño Passive House, la norma BODYE, componentes certificados o edificios construidos — o sube un workbook para fundamentar las respuestas en tus propios números.",
  "conv.traceClaim": "Cada número de la respuesta traza hasta su celda o norma.",
  "conv.retryAria": "Reintentar pregunta",
  "conv.hideFormula": "Ocultar fórmula",
  "conv.showFormula": "Mostrar fórmula",
  "conv.inspectAria": "Inspeccionar {coord}",
  "conv.inspectCellAria": "Abrir celda {coord}",
  "conv.unverified": "Cita no verificada",
  "conv.citationFabricated":
    "Cita inventada — el modelo nombró una fuente que no existe, así que la plataforma la eliminó.",
  "conv.streamFailed": "Fallo en la transmisión",
  "conv.replayNote":
    "Este turno se reprodujo desde una conversación guardada: la llamada está registrada, pero su resultado no se guardó y no puede mostrarse.",
  "conv.unresolvedNote":
    "Este turno terminó antes de que esta llamada devolviera un resultado: pudo detenerse, fallar o cortarse por un límite de tiempo o de rondas.",
  "conv.answersources": "Fuentes de la respuesta",
  "conv.fromFile": "De tu archivo",
  "conv.fromPhi": "De la base de conocimiento BODYE",
  "conv.fromProjectContext": "Del contexto registrado del proyecto",
  "conv.toolSucceeded": "Herramienta completada",
  "conv.toolFailed": "Herramienta fallida",
  "conv.outcomeNotRecorded": "Resultado no registrado en la reproducción",
  "conv.callDidNotFinish": "La llamada no terminó",
  "conv.outcomeNotRecordedHelp": "Esta llamada se ejecutó en un turno anterior; el backend guarda la llamada, no su resultado.",
  "conv.callDidNotFinishHelp": "El turno terminó antes de que esta llamada devolviera un resultado — pudo detenerse, fallar, o cortarla un límite de tiempo o de rondas.",
  // `read_result` (Wave 2 / T3). «Releer», nunca «Leer»: una segunda línea con
  // forma de read_file se lee como una segunda medición, y esta no genera
  // ningún id citable.
  "conv.narrateReadResult": "Releer resultado guardado · {locator}",
  "conv.narrateReadResultFrom":
    "Releer resultado guardado · {locator} · desde el carácter {offset}",
  "stage.reading": "Leyendo",
  "stage.thinking": "Pensando",
  "stage.working": "Trabajando",
  "stage.answering": "Respondiendo",
  "stage.agentStatus": "Estado del agente",
  // El canal de revisión (A5) — ver la nota en el diccionario en.
  "review.plan": "Plan — esperando tu decisión",

  // La tarjeta revisable del modo plan (A4) — ver la nota en el diccionario en.
  // El botón se traduce; el mensaje que envía, no: "Approve" es un token de
  // protocolo que el backend compara contra un conjunto cerrado.
  "plan.decide":
    "Apruébalo para ejecutarlo, o responde qué cambiar — cualquier respuesta que no sea una aprobación vuelve al modelo como comentario sobre este plan, con tus propias palabras.",
  "plan.soft":
    "El modo plan es blando. Lo que frena un cambio es que la plataforma rechace una herramienta que escribe en el libro antes de ejecutarla, no un bloqueo del archivo — y el plan de arriba es una propuesta, no el registro de algo que haya ocurrido.",
  "plan.approve": "Aprobar",

  "knowledgeSave.heading": "Guardar conocimiento observado",
  "knowledgeSave.refresh": "Actualizar conocimiento guardado",
  "knowledgeSave.empty": "No hay propuestas de guardado de conocimiento en esta conversación.",
  "knowledgeSave.exactText": "Al confirmar se guarda exactamente el texto obtenido que se muestra abajo, no el resumen del asistente.",
  "knowledgeSave.notAuthority": "El conocimiento web guardado no constituye directrices BODYE verificadas ni evidencia certificada del proyecto.",
  "knowledgeSave.inspect": "Inspeccionar el texto completo que se guardará",
  "knowledgeSave.truncated": "La página obtenida se ha truncado. Solo se guardará el fragmento completo que se muestra aquí, no toda la página.",
  "knowledgeSave.scope.owner": "Conocimiento privado de tu cuenta",
  "knowledgeSave.scope.project": "Conocimiento del proyecto {project}",
  "knowledgeSave.scope.global": "Candidato a conocimiento global",
  "knowledgeSave.globalCandidate": "Los candidatos globales no se publican para otros usuarios hasta que los apruebe un administrador.",
  "knowledgeSave.source": "Tipo de fuente: {source}",
  "knowledgeSave.retrieved": "Obtenido el",
  "knowledgeSave.terms": "Condiciones de la fuente: {terms}",
  "knowledgeSave.hash": "Huella del contenido",
  "knowledgeSave.expires": "La confirmación caduca el",
  "knowledgeSave.confirm": "Confirmar guardado",
  "knowledgeSave.cancel": "Cancelar guardado",
  "knowledgeSave.busy": "Actualizando…",
  "knowledgeSave.loadFailed": "No se pudo actualizar el conocimiento guardado. Reintenta para ver su estado actual.",
  "knowledgeSave.actionFailed": "No se ha confirmado la acción. Si falló la conexión, actualiza su estado antes de reintentar.",
  "knowledgeSave.state.pending": "Pendiente de tu confirmación — no guardado",
  "knowledgeSave.state.confirmed": "Confirmación registrada",
  "knowledgeSave.state.cancelled": "Cancelado — esta solicitud no ha guardado contenido",
  "knowledgeSave.state.expired": "Confirmación caducada",
  "knowledgeSave.state.revoked": "Autorización revocada",
  "knowledgeSave.receipt": "Recibo de guardado persistido",
  "knowledgeSave.receiptMissing": "No hay un recibo verificado disponible. Actualiza antes de dar el guardado por hecho.",
  "knowledgeSave.sourceId": "ID de la fuente",
  "knowledgeSave.chunkId": "ID del fragmento",
  "knowledgeSave.storedStatus": "Estado almacenado: {status}",
  "knowledgeSave.status.candidate": "candidato",
  "knowledgeSave.status.approved": "aprobado",
  "knowledgeSave.status.rejected": "rechazado",
  "knowledgeSave.status.unknown": "desconocido",
  "knowledgeSave.created": "Nueva fuente almacenada",
  "knowledgeSave.existing": "Fuente almacenada existente reutilizada",
  "knowledgeSave.replayed": "Se ha devuelto el recibo de confirmación existente; sin duplicar el guardado",

  // ── cell inspector ───────────────────────────────────────────────────────
  "inspector.value": "Valor",
  "inspector.formula": "Fórmula",
  "inspector.graphStats": "Estadísticas del grafo",
  "inspector.derivationChain": "Cadena de derivación",
  "inspector.depth": "profundidad:",
  "inspector.truncated": "truncado a profundidad {n}",
  "inspector.directInputs": "Entradas directas ({n})",
  "inspector.loading": "Cargando la celda {coord}…",
  "inspector.openGraph": "Abrir vista de grafo",
  "inspector.close": "Cerrar inspector de celda",
  "inspector.inspect": "Inspeccionar {coord}",

  // ── evidence table ───────────────────────────────────────────────────────
  "evidence.other": "Otros",
  "evidence.bodyEConstant.section": "Constantes Passivhaus",
  "evidence.bodyEConstant.badge": "constante PH",
  "evidence.bodyEConstant.group": "Aplicadas por la plataforma",
  "table.lane": "Procedencia",
  "table.label": "Etiqueta",
  "table.value": "Valor",
  "table.location": "Ubicación",

  // ── graph view ───────────────────────────────────────────────────────────
  "graph.title": "Vista de grafo",
  "graph.dag": "DAG",
  "graph.sankey": "Sankey",
  "graph.empty": "Haz clic en una celda del inspector para cargar su grafo de derivación.",
  "graph.loadingDefault": "Cargando la derivación por defecto…",
  "graph.nodes": "{n} nodos",
  "graph.edges": "{n} aristas",
  "graph.ceiling": "Límite del cliente: ~300 nodos — solo se muestra la ruta de derivación",
  "graph.truncatedNotice": "Mostrando las primeras {shown} de {total} celdas — reduce la profundidad para verlas todas.",
  "graph.derivationAria": "Grafo de derivación",
  "graph.sankeyAria": "Balance anual de energía de calefacción",
  "graph.close": "Cerrar vista de grafo",
  "graph.showingFirst": "Mostrando los primeros {n} de {m} celdas — reduce la profundidad para una vista completa.",
  "graph.loadingRenderer": "Cargando el renderizador del grafo…",
  "graph.loadingSankey": "Cargando el diagrama Sankey…",
  "graph.aria": "Grafo de derivación",

  // ── sankey ───────────────────────────────────────────────────────────────
  "sankey.title": "Balance energético — anual",
  "sankey.loading": "Leyendo el balance del workbook…",
  "sankey.losses": "{n} {unit} de pérdidas cubiertas por",
  "sankey.usableGains": "{n} de ganancias útiles",
  "sankey.delivered": "{n} de calor entregado",

  // ── tool result views ────────────────────────────────────────────────────
  "tool.writable": "Escribibles ({n})",
  "tool.refused": "Rechazados ({n})",
  "tool.changeInstead": "Cambia esto en su lugar",
  "tool.current": "(actualmente {value})",
  "tool.manual": "manual — esta plataforma no puede escribirlo",
  "tool.choices": "{n} opciones disponibles (p. ej. {list}) vía list_component_options",
  "tool.cell": "Celda",
  "tool.contributor": "Contribuyente",
  "tool.drivingInputs": "Entradas principales",
  "tool.share": "Cuota",
  "tool.kpi": "KPI",
  "tool.current2": "Actual",
  "tool.precision": "Precisión",
  "tool.applyWith": "Aplicar con {tool}",
  "tool.writes": "Escribe:",
  "tool.usableOf": "{n} de {m} utilizables",
  "tool.noContributors": "Este KPI no tiene tabla de contribuyentes.",
  "tool.compliance.verdict.pass": "Cumple",
  "tool.compliance.verdict.fail": "No cumple",
  "tool.compliance.verdict.incomplete": "Incompleto",
  "tool.compliance.binding": "Lo decide",
  "tool.compliance.limit": "límite {limit}",
  "tool.compliance.limitsFrom": "límites de {source}",
  "tool.compliance.noCriteria": "No se evaluó ningún criterio.",
  "tool.recalc.kpi": "KPI",
  "tool.recalc.before": "Antes",
  "tool.recalc.after": "Después",
  "tool.recalc.delta": "Cambio",
  "tool.recalc.applied": "Aplicado: {levers}",
  "tool.recalc.noOutputs": "El recálculo no devolvió ningún KPI.",
  "tool.recalc.notWritable": "No escrito: {levers}. Las cifras de abajo no lo incluyen.",
  "tool.recalc.partialWrite": "Una ranura de escritura no entró. Las cifras de abajo son de las que sí.",
  // ── F5.9 ────────────────────────────────────────────────────────────────────
  "tool.recalc.verification.verified.label": "verificado",
  "tool.recalc.verification.exact.label": "medido",
  "tool.recalc.verification.exact": "LibreOffice recalculó el workbook con este cambio y leyó estos valores de vuelta: son exactos.",
  "tool.recalc.verification.no_changes_applied.label": "no se escribió nada",
  "tool.recalc.verification.no_changes_applied": "No se pudo escribir ninguna palanca en el workbook, así que no se recalculó nada y no se reporta ningún indicador.",
  "tool.recalc.verification.unverified.label": "sin verificar",
  "tool.recalc.verification.unverified": "Recalcular el workbook SIN MODIFICAR no reproduce los valores que Excel guardó en él, así que no se puede confiar en ningún indicador recalculado. No se reporta ninguna cifra, porque una cifra sin verificar sería una suposición.",
  "tool.recalc.verification.failed.label": "recálculo fallido",
  "tool.recalc.verification.failed": "El recálculo no llegó a completarse, así que no hay nada que reportar.",
  "tool.recalc.verification.broken_by_change.label": "rompe el modelo",
  "tool.recalc.verification.broken_by_change": "Este cambio rompió el modelo del propio workbook; el archivo en sí está bien. Cualquier indicador aquí sería aritmética sobre un edificio roto, así que no se reporta ninguno.",
  "tool.recalc.verification.unrecognised": "Estado de recálculo no reconocido \"{status}\": se trata como más débil que verificado, porque suponer en la dirección tranquilizadora es el único error que este distintivo no debe cometer.",
  "tool.recalc.verification.checked": "Se reprodujeron {n} indicadores en caché.",
  "tool.recalc.verification.verified": "La copia recalculada reprodujo sus propios valores en caché — estas cifras son exactas.",
  "tool.recalc.variants": "{n} variantes recalculadas",
  "tool.recalc.rankedBy": "ordenadas por {key}",
  "tool.recalc.deadEnd": "Rompe el modelo — se probaron todas las ranuras de escritura.",
  "tool.recalc.deadEndUnproven": "Rompió el modelo, y no se diagnosticó ninguna ranura. Vuelve a ejecutarla sola antes de darla por sin efecto.",
  "tool.compliance.unknowns": "{n} criterios no se pudieron leer — es un hueco en lo medido, no un incumplimiento de la norma.",
  "tool.noPlan": "No se devolvieron pasos del plan.",
  "tool.noOptions": "No hay opciones utilizables.",
  "tool.noKpiReached": "Ningún KPI Passive House es alcanzable por aristas de fórmula desde esta celda.",
  "tool.currentPick": "Elección actual",
  "tool.legalOptions": "Opciones legales para esta celda",
  "tool.monthlySeries": "(serie mensual, no un desglose de contribuyentes)",
  "tool.dormantPath": "ruta inactiva",
  "tool.dormantPathHelp": "Todos los caminos hasta este KPI pasan por un término de cálculo desactivado — solo alcanzable estructuralmente.",
  "tool.showing": "(mostrando {n})",

  // ── read_result (Wave 2 / T3) ────────────────────────────────────────────
  // Rango más total verdadero: el ejecutor tiene abierto el texto guardado
  // entero, así que conoce las dos mitades. Nada aquí se formula como medición.
  "tool.readResult.noIds": "relectura · sin ids nuevos",
  "tool.readResult.noIdsTitle":
    "Reabre el texto guardado de un resultado anterior. No mide nada y no genera ningún id citable: cita los ids que dio el resultado original.",
  "tool.readResult.chars": "Caracteres {from}–{to} de {total}",
  "tool.readResult.lines": "líneas {from}–{to} de {total}",
  "tool.readResult.frameBoundary":
    "Esta página termina antes para no partir un bloque citado por la mitad.",
  "tool.readResult.emptyPage": "Esta página está vacía.",
  "tool.readResult.continues": "Continúa en el carácter {next}.",
  "tool.readResult.end": "Fin del resultado guardado.",

  // ── panel de trayectoria (Wave 3 / U8) ───────────────────────────────────
  // El panel que muestra lo que el turno HIZO de verdad: qué herramienta se
  // ejecutó, en qué ronda y cuánto tardó. «Traza» es el término del oficio para
  // el registro paso a paso; «rastro» o «huella» dirían otra cosa.
  "trajectory.title": "Trayectoria",
  "trajectory.subtitle": "Qué se ejecutó, en qué ronda y cuánto tardó.",
  "trajectory.show": "Mostrar la trayectoria",
  "trajectory.hide": "Ocultar la trayectoria",
  "trajectory.toggleAria": "Mostrar u ocultar la trayectoria del turno",
  "trajectory.close": "Cerrar el panel de trayectoria",
  "trajectory.loading": "Cargando la traza…",
  "trajectory.loadFailed": "No se pudo cargar la traza de este turno.",
  // TRES formas de no tener traza, y por eso son tres cadenas distintas.
  // `empty` no afirma ninguna causa: es lo único honesto cuando la ruta no
  // devuelve eventos y nada distingue «se purgó» de «nunca se escribió». Las
  // otras dos son para cuando la causa SÍ se conoce, y no valen para adivinar:
  // decir «el registro está desactivado» de un turno purgado sería un
  // diagnóstico inventado, justo lo que el borrado de citas existe para evitar.
  "trajectory.empty": "No hay traza registrada para este turno.",
  "trajectory.expired":
    "Ya no se conserva la traza paso a paso de este turno. La respuesta y su evidencia no se ven afectadas.",
  // Parametrizado, no fijo: la retención es configurable
  // (`PLATFORM_TURN_EVENTS_MAX_TURNS`, `PLATFORM_TURN_EVENTS_MAX_AGE_DAYS`; por defecto
  // 100 y 90), así que un «100 turnos / 90 días» literal sería una afirmación
  // sobre otro despliegue. Muéstralo solo junto a una cifra que dé el servidor.
  "trajectory.retentionPolicy":
    "Las trazas se conservan para los {turns} turnos más recientes de cada conversación, y durante {days} días.",
  "trajectory.loggingOff":
    "El registro de turnos está desactivado en este servidor, así que no se guardó ninguna traza de este turno. La respuesta y su evidencia no se ven afectadas.",
  "trajectory.round": "Ronda {n}",
  "trajectory.roundOneCall": "1 llamada",
  "trajectory.roundManyCalls": "{n} llamadas",
  // «Propia» es la palabra que sostiene esto: `ms` es el reloj de ESTA llamada,
  // no el de la ronda ni el del turno. Además es OPCIONAL en el cable, así que
  // una fila sin `ms` necesita un texto que no se lea como «0 ms».
  "trajectory.durationMs": "{ms} ms",
  "trajectory.durationS": "{s} s",
  "trajectory.durationLabel": "Duración propia de esta llamada, no la de la ronda.",
  "trajectory.durationUnknown": "duración no registrada",

  // ── indicadores de integridad (Wave 3 / U8) ──────────────────────────────
  // Los cuatro contadores que `/ops/turns` ya publica por turno. Cada etiqueta
  // es un sintagma nominal a secas para que el número se pinte al lado: meter
  // la concordancia de número de dos idiomas dentro de una misma cadena es una
  // trampa, y `integrity.chipAria` lleva el recuento para el lector de pantalla.
  "integrity.title": "Integridad",
  "integrity.clean": "Este turno no presenta incidencias de integridad.",
  "integrity.chipAria": "{label}: {n}",
  // ── F5.9 ────────────────────────────────────────────────────────────────────
  "integrity.mismatchDetails": "Ver qué cifras",
  "integrity.mismatchDetailsHide": "Ocultar",
  "integrity.mismatchRow": "La respuesta dijo {figure}, citando {label}, que vale {value}.",
  "integrity.mismatchRowBare": "La respuesta dijo {figure}, citando [{ref}], que vale {value}.",
  "integrity.mismatchCapped": "El servidor registra 8 como máximo; en este turno hubo {n}.",
  "integrity.mismatchTitle": "Cifras que contradicen la evidencia citada para ellas",
  "integrity.citationValueMismatches": "Citas con valor discrepante",
  "integrity.citationValueMismatchesTitle":
    "Una cifra de la respuesta no coincide con el valor de la referencia que cita. La referencia existe; la cifra que se apoya en ella la contradice.",
  // Dice lo mismo que `conv.citationFabricated`, que marca UNA de esas citas en
  // el texto; esto es su recuento. Mantén las dos a la par: quien lea «la
  // eliminó» en la marca y otra cosa en el indicador aprende que una de las dos
  // está suponiendo.
  "integrity.unresolvedCitations": "Citas sin resolver",
  "integrity.unresolvedCitationsTitle":
    "El modelo nombró una fuente que no existe, así que la plataforma la eliminó antes de enviar la respuesta.",
  "integrity.toolFailures": "Fallos de herramienta",
  "integrity.toolFailuresTitle":
    "Llamadas a herramientas que se ejecutaron y devolvieron un error en este turno.",
  "integrity.refusedCalls": "Llamadas rechazadas",
  "integrity.refusedCallsTitle":
    "Llamadas que la plataforma rechazó en vez de ejecutar: un argumento inválido o no visto, un callejón sin salida, o unos argumentos que no pudo leer.",

  // ── the three cards added 2026-09-01: `cells`, `passages`, `findings` ──
  // They take 7 of the 19 tools that reached the reader as raw JSON.
  // `tool.count.*` is shared by all three: a list that is a SAMPLE has to
  // say so, and two of its producers cannot say it themselves —
  // `get_node_neighbors` drops its truncation flag past the collapsed
  // line, and `locate_concept` has no truncation flag at all.
  "tool.cells.coordinate": "Celda",
  "tool.cells.value": "Valor",
  "tool.cells.label": "Etiqueta",
  "tool.cells.sheet": "Hoja",
  "tool.cells.formula": "Fórmula",
  "tool.cells.namedRange": "Rango con nombre",
  "tool.cells.taxonomy": "Tipo",
  "tool.cells.reachesKpi": "Alcanza un KPI",
  "tool.cells.switchedOffBy": "Desactivada por",
  "tool.findings.crashedCells": "Celdas rotas",
  "tool.findings.unresolvedNames": "Nombres sin resolver",
  "tool.cells.center": "Centrado en {coord}",
  "tool.cells.direction": "dirección {dir}",
  "tool.cells.depth": "profundidad {n}",
  "tool.cells.edges": "{n} enlaces entre estas celdas — esta tabla lista las celdas, no la topología",
  "tool.cells.none": "No se devolvió ninguna celda.",
  "tool.cells.yes": "sí",
  "tool.count.returned": "se muestran {n}",
  "tool.count.of": "de {n} encontradas",
  "tool.count.shownOnly": "{n} mostradas — esta herramienta no dice cuántas existen",
  "tool.count.shownOnlyTitle": "Su recuento es la longitud de la lista que estás viendo, no el número de coincidencias del libro.",
  "tool.count.truncated": "recortado",
  "tool.count.truncatedTitle": "La respuesta es parcial: la herramienta paró antes del final.",
  "tool.count.scanned": "{n} exploradas",
  "tool.count.scanCapped": "la exploración llegó a su tope",
  "tool.count.reached": "{n} alcanzadas",
  "tool.passages.query": "Búsqueda: {q}",
  "tool.passages.none": "Ningún pasaje.",
  "tool.passages.score": "puntuación {n}",
  "tool.passages.licence": "Licencia",
  "tool.passages.grounding.grounded": "con fundamento",
  "tool.passages.grounding.weak": "con fundamento débil",
  "tool.passages.grounding.none": "sin fundamento",
  "tool.passages.grounding.unavailable": "corpus no disponible",
  "tool.passages.grounding.groundedTitle": "El corpus respondió bien a esta pregunta.",
  "tool.passages.grounding.weakTitle": "El corpus devolvió algo, pero puede no responder a la pregunta. Lee los pasajes antes de apoyarte en ellos.",
  "tool.passages.grounding.noneTitle": "Nada del corpus responde a esto. No trates los pasajes de abajo como fuente.",
  "tool.passages.grounding.unavailableTitle": "No se pudo leer el corpus, así que nada de aquí se apoya en él.",
  "tool.findings.aboutTheFile": "Son defectos del libro en sí. No interviene ninguna norma y nada de esto dice que el edificio incumpla.",
  "tool.findings.verdict.problems": "problemas encontrados",
  "tool.findings.verdict.dormant": "correcto, con términos desactivados",
  "tool.findings.verdict.sound": "correcto",
  "tool.findings.cycles": "{n} referencias circulares",
  "tool.findings.crashed": "{n} celdas rotas",
  "tool.findings.unresolved": "{n} nombres sin resolver",
  "tool.findings.dormant": "{n} términos desactivados",
  "tool.findings.none": "Ningún hallazgo de regla.",
  "tool.findings.fix": "Arreglo sugerido",
  "tool.findings.detected": "encontrado {v}",
  "tool.findings.expected": "esperado {v}",
  "tool.findings.confidence": "confianza {v}",

  // ── five required fields no view drew (2026-09-01) ──
  // `ranked_by_u` and `breaking_slots` had ZERO hits in web/src. The
  // second is the one that matters: CLAUDE.md records `Variants!G614`
  // as a write slot that made PER "improve" by -99.06, and that number
  // reached three real answers before anyone noticed.
  "tool.recalc.breakingSlots": "La ranura de escritura {slots} rompe este libro y se dejó sin tocar. Los números de abajo se midieron sin ella.",
  "tool.options.breakingSlots": "Se sabe que la ranura de escritura {slots} rompe este libro. Un componente escrito ahí devuelve números que no son de este edificio.",
  "tool.options.rankedBy": "Ordenado por valor U — el orden que se le dio al modelo, y hasta ahora el único que tenía.",
  "tool.options.col.value": "Componente",
  "tool.options.col.uf": "Uf",
  "tool.options.col.ug": "Ug",
  "tool.options.col.g": "g",
  "tool.options.col.hr_efficiency": "Rend. RC",
  "tool.options.col.electric_w_per_m3h": "W/(m³/h)",

  // ── the plan switch (2026-09-01) ──
  // "Show me the change first" is the reader's sentence about their own
  // situation; "plan mode" is ours. MEASURED, not "made" or "written":
  // all three gated tools write to a COPY, and a reader told their file
  // was about to be modified would be told something false.
  // No `plan.toggleAria` — an aria-label OVERRIDES the visible text, and a
  // 20-word one breaks the getByRole("switch", { name }) lookup that
  // proves a screen-reader user can reach the control at all.
  "plan.toggle": "Muéstrame el cambio primero",
  "plan.toggleHelp":
    "Antes de medir un cambio, se le pide al asistente que escriba qué intentaría — qué valor, qué espera y qué lo dejaría en evidencia — y no puede medir un cambio hasta que lo apruebes. Las preguntas que sólo leen el workbook no se ven afectadas. Tu archivo no se modifica en ningún caso: un cambio se mide sobre una copia. Este interruptor es independiente de la búsqueda web.",
  "plan.waiting": "Hay un plan esperando tu decisión — apruébalo, o di qué cambiar.",
  "plan.on":
    "Activado en esta conversación — no se medirá nada hasta que lo apruebes.",
  "conv.effortTitle": "Esfuerzo de razonamiento (off, low, high, max)",
  "conv.effortAria": "Esfuerzo de razonamiento",
  "conv.webSearchLabel": "Búsqueda web: {state}",
  "conv.webSearchStateOn": "ACTIVADA",
  "conv.webSearchStateOff": "DESACTIVADA",
  "conv.webSearchTitle": "Permitir que el asistente busque, abra e investigue fuentes web externas. Es independiente del modo plan.",
  "conv.webSearchAria": "Búsqueda web",

  // ── saving an answer (2026-09-01) ──
  // The disclaimer is repeated here rather than read from the turn: the
  // file leaves the building, and a document whose disclaimer depended on
  // a field being present would lose it exactly when a corpus-only answer
  // carried none. `toolkit.DISCLAIMER` is the same sentence; a test pins
  // that they agree.
  "export.save": "Guardar esta respuesta",
  "export.saveTitle":
    "Un archivo HTML autocontenido: la respuesta, cada cita resuelta al mismo número que ves aquí, y la tabla de evidencias con sus identificadores.",
  "export.evidence": "Evidencias",
  "export.turn": "Turno",
  "export.lanes": "Respondido desde",
  "export.col.lane": "Carril",
  "export.col.label": "Qué",
  "export.col.value": "Valor",
  "export.col.where": "Dónde",
  "export.col.refId": "Id de referencia",
  "export.disclaimer":
    "Estimación en fase de diseño a partir del workbook subido — no es una certificación Passive House.",
  "export.docTitle": "Respuesta Passive House Copilot",

  // ── the improved workbook (2026-09-01) ──
  // `workbook.intact` carries a MEASURED count from the server, not a
  // promise: it is the difference between a file a consultant can put in
  // front of a client and one they cannot. The evaluator's own copy —
  // the obvious thing to hand over — drops 321 of 551 parts.
  "workbook.build": "Descargar este workbook",
  "workbook.building": "Preparando tu workbook…",
  "workbook.buildTitle":
    "Tu propio archivo con este cambio aplicado. Tarda un momento: el cambio se escribe igual que se midió.",
  "workbook.download": "Descargar {name}",
  "workbook.intact":
    "{copied} de {total} partes son idénticas byte a byte al archivo que subiste — todos los gráficos, dibujos y diseños de impresión.",
  "workbook.recalcOnOpen":
    "Sólo se escribieron celdas de entrada, así que los resultados los calcula tu propia hoja. Excel lo hace al abrir el archivo; LibreOffice NO — pulsa Ctrl+Shift+F9, o pon Herramientas > Opciones > Calc > Fórmula > Recálculo al cargar el archivo en \"Recalcular siempre\".",

  // ── `run`: work that has started, which is not an answer (2026-09-01) ──
  // `tool.run.excluded` is SHOWN and not hidden: two of those levers change
  // which standard the building is judged against, and a consultant wants
  // to see without asking that the platform did not consider relabelling
  // their building.
  "tool.run.state.started": "iniciada",
  "tool.run.state.running": "en curso",
  "tool.run.state.done": "terminada",
  "tool.run.state.failed": "no terminó",
  "tool.card.fallback": "Este resultado no pudo dibujarse como tarjeta. Debajo está la salida de la herramienta, sin cambios.",
  "tool.findings.severity.high": "ALTA",
  "tool.findings.severity.medium": "MEDIA",
  "tool.findings.severity.low": "BAJA",
  "tool.count.shownOf": "se muestran {n} de {total}",
  "tool.run.target": "{kpi} por debajo de {limit}",
  "tool.run.willMeasure": "Medirá {n} palancas, un recálculo exacto cada una:",
  "tool.run.excluded": "No consideradas, y por qué:",
  "export.disclaimerCorpus":
    "Respondido desde el corpus de conocimiento Passive House — no se abrió ningún workbook para esto, y no es una certificación Passive House.",
  "export.disclaimerProjectContext":
    "Incluye contexto registrado del proyecto con su autor y periodo de vigencia; estas afirmaciones no son evidencia técnica verificada de forma independiente ni una certificación Passive House.",
  "export.disclaimerBodyEConstant":
    "Incluye una constante Passivhaus aplicada por la plataforma donde el libro no indica límite — no procede de este libro, no es una cita de la norma ni una certificación Passive House.",
  "export.turnLocal": "Turno (id local, no registrado en el servidor)",
  "export.thread": "Hilo",
  // ── F5.4 ────────────────────────────────────────────────────────────────────
  // ── F5.4 ────────────────────────────────────────────────────────────────────
  "conv.narrateReadFile": "Leer el workbook",
  "conv.narrateExplainNumber": "Explicar {coord}",
  "conv.narrateExplainNumberDepth": "Explicar {coord} · profundidad {depth}",
  "conv.narrateExplainNumberCell": "la celda",
  "conv.narrateFindLevers": "Buscar palancas para {kpi}",
  "conv.narrateFindLeversBare": "el indicador",
  "conv.narrateAuditFile": "Auditar el workbook",
  "conv.narrateCheckCompliance": "Comprobar los criterios PH",
  "conv.narrateEvaluateChange": "Evaluar el cambio · {levers}",
  "conv.narrateEvaluateChangeBare": "Evaluar el cambio",
  "conv.narrateSweepOne": "Medir 1 escenario",
  "conv.narrateSweepMany": "Medir {n} escenarios",
  "conv.narrateSweepSeveral": "Medir varios escenarios",
  "conv.narrateFindCells": "Buscar celdas · {filter}",
  "conv.narrateFindCellsBare": "Buscar celdas",
  "conv.narrateLocateConcept": "Localizar \"{query}\" en el workbook",
  "conv.narrateReviewCertification": "Revisar la evidencia de certificación",
  "conv.narrateCompareFiles": "Comparar archivos",
  "conv.narrateSearchKnowledge": "Buscar en la base BODYE · \"{query}\"",
  "conv.narrateSearchKnowledgeBare": "Buscar en la base de conocimiento BODYE",
  "conv.narrateLookupReference": "Consultar {dataset}",
  "conv.narrateLookupReferenceQuery": "Consultar {dataset} · \"{query}\"",
  "conv.narrateLookupReferenceBare": "datos de referencia",
  "conv.narrateExportAnswer": "Exportar la respuesta",
  "conv.narrateRemember": "Actualizar la memoria",
  "conv.narrateResultFailed": "{name} ha fallado: {error}",
  "conv.narrateResultUnknownError": "error desconocido",
  "conv.narrateResultKeys": "{name} devolvió {{keys}…}",
  "conv.narrateResultDone": "{name} ha terminado",
  "ask.example1": "¿Qué es EnerPHit y en qué se diferencia de Passive House?",
  "ask.example2": "¿Cómo consigo n50 ≤ 0,6 en construcción modular de madera?",
  "ask.example3": "¿Qué ventanas certificadas tienen el Uw más bajo?",
  "ask.example4": "¿Cuáles son los criterios Passive House para un clima templado cálido?",
  "briefing.q.kpiFail": "¿Por qué {label} está en {value} frente al límite de {limit}? ¿Cuáles son los principales contribuyentes?",
  "briefing.q.kpiFix": "¿Qué cambios llevarían {label} al cumplimiento?",
  "briefing.q.unresolved": "El archivo tiene {n} referencias sin resolver: ¿qué celdas están afectadas y repercuten en los indicadores?",
  "briefing.q.cycles": "Hay {n} referencias circulares en el workbook. ¿A qué indicadores afectan?",
  "briefing.q.crashed": "{n} celdas tienen valores de error (#REF!, #DIV/0!, etc.). ¿Cuáles están en la cadena de cálculo de los indicadores?",
  "briefing.q.compliant": "¿Cumplo los criterios de Passive House Classic? Muéstrame el resumen de la hoja Verification.",
  "briefing.q.audit": "Audita el workbook: ¿hay valores fijados a mano sospechosos o inconsistencias?",
  "briefing.q.derivation": "Muéstrame la cadena de derivación de la celda de demanda de calefacción.",
  "briefing.q.unknownValue": "desconocido",
  // ── F5.8 ────────────────────────────────────────────────────────────────────
  "tool.generic.clipped": "Mostrando los primeros {shown} de {total} caracteres. Esta carga no tiene tarjeta; está entera en la evidencia de la respuesta.",
  "tool.submission.title": "¿Aceptaría un certificador esta evidencia?",
  "tool.submission.evidenced": "con evidencia",
  "tool.submission.defaulted": "valor por defecto de la plantilla",
  "tool.submission.missing": "falta",
  "tool.submission.not_evaluable_by_platform": "no evaluable aquí",
  "tool.submission.notEvaluableNote": "No es una carencia que esta plataforma pueda cerrar: aquí no hay ningún solver aceptado por certificación para ello.",
  "tool.submission.claimed": "Clase reclamada: {cls}",
  "tool.submission.criteria": "Evaluado frente a {version}",
  "tool.submission.source": "Fuente: {source}",
  "tool.submission.noRequirements": "No se evaluó ningún requisito.",
  "briefing.compile.stuck": "Esta compilación lleva {s} s más de lo que nada debería seguir ejecutándose, y no la ha cancelado nada. Está ocupando el carril del workbook; hay que reiniciar el backend para liberarlo. {detail}",
  "briefing.compile.stuck.bare": "Esta compilación lleva {s} s más de lo que nada debería seguir ejecutándose, y no la ha cancelado nada. Está ocupando el carril del workbook; hay que reiniciar el backend para liberarlo.",
  "a11y.loading": "Cargando",
  "brand.tagline": "Análisis Passive House",
  "a11y.kpiTable": "Indicadores PHPP",
  "a11y.kpisReached": "Indicadores alcanzados por este cambio",
  "briefing.loadFailed": "No se pudo cargar el informe",
  "briefing.compileFailed": "La compilación del grafo ha fallado.",
  "briefing.queueFailed": "No se pudo encolar una compilación.",
  "briefing.compileTimeout": "La compilación del grafo no terminó en {s} s. El workbook puede ser inusualmente grande, o algo ha ido mal.",
  "cell.loadFailed": "No se pudo cargar la celda",
  "graph.noSeed": "No hay ninguna coordenada de KPI con la que sembrar el grafo.",
  "graph.seedFailed": "No se pudo cargar el grafo por defecto.",
  "sidebar.newConversationLabel": "Nueva conversación",
  "sidebar.noneYet": "Todavía no hay ninguna.",
  "sidebar.renameProjectFailed": "No se pudo renombrar el proyecto.",
  "precision.exact": "arista exacta",
  "precision.exactTitle": "Alcanzado por una arista de fórmula directa en el propio grafo del workbook: una prueba.",
  "precision.table": "derivado de tabla",
  "precision.tableTitle": "Alcanzado a través de un rango de tabla colapsado, no de una arista de fórmula directa: una afirmación de pertenencia, no una prueba.",
  "precision.joined": "derivado de un cruce",
  "precision.joinedTitle": "Alcanzado a través de una búsqueda mediada por valores. Solo se sostiene con los valores con los que se resolvió: la más débil de las tres afirmaciones.",
  "precision.unknownTitle": "Precisión no reconocida \"{precision}\": se trata como una afirmación más débil que exacta.",
};

/**
 * The dictionaries themselves, read-only — the affordance the parity gate needs.
 *
 * The contract "every new string goes through `useI18n` (en/es)" had no gate, and
 * it CANNOT have one through `translate()` alone, for two measured reasons:
 *
 *   1. `translate` takes a key and returns a string. It cannot enumerate keys, so
 *      a missing one is not merely ambiguous — it is unreachable.
 *   2. `translate("es", k) === translate("en", k)` does not mean "missing from
 *      `es`". Measured 2026-08-30 on this file: **10 of 238 keys hold the same
 *      string in both dictionaries on purpose** — `time.min`, `time.hour`,
 *      `time.day`, `time.date`, `graph.dag`, `graph.sankey`, `tool.kpi`,
 *      `trajectory.durationMs`, `trajectory.durationS`, `integrity.chipAria`.
 *      A gate built on value equality would report all ten as defects on day one,
 *      and a gate that cries wolf ten times gets an `expect.soft` within a week.
 *
 * So the gate needs the key SETS, which is exactly what this exports and nothing
 * more. The gate itself is another unit's to write; this only unblocks it. The
 * fallback chain in `translate` (locale → `en` → the key) is deliberately NOT
 * changed: a missing string must still render something rather than blank a label
 * in production. The gate is what stops one shipping; the fallback is what stops
 * one being fatal.
 */
export const DICTIONARIES: Readonly<Record<Locale, Readonly<Record<string, string>>>> =
  Object.freeze({ en, es });

export function translate(locale: Locale, key: string, vars?: Vars): string {
  let s = (locale === "en" ? en : es)[key] ?? en[key] ?? key;
  if (vars) {
    for (const [k, v] of Object.entries(vars)) {
      s = s.replaceAll(`{${k}}`, String(v));
    }
  }
  return s;
}

/**
 * The reader's locale: their stored choice, else their browser, else the default.
 *
 * This function could not detect ENGLISH until 2026-09-04. It returned "es" for a
 * browser asking for Spanish and then fell through to `DEFAULT_LOCALE` — which is
 * also "es" — for everything else, so an `en-US` browser was handed Spanish and
 * the only route to English was clicking the toggle. The module's own header says
 * the locale is "detected from the browser"; it detected exactly one.
 *
 * It was found by the Playwright projection added for the Spanish path: the
 * ENGLISH suite could not pass, on any machine, because nothing could make the
 * app render in English.
 *
 * The rule now, and it is deliberately narrow — this product ships two
 * dictionaries and the toggle is ES ⇄ EN:
 *
 *   asks for Spanish  -> "es"
 *   asks for English  -> "en"
 *   asks for anything else, or has no navigator -> DEFAULT_LOCALE ("es")
 *
 * A French reader still gets Spanish, because Spanish is what this product
 * defaults to and guessing English for them would be a different guess, not a
 * better one. A stored choice always wins over both.
 */
export function detectLocale(): Locale {
  try {
    const stored = localStorage.getItem("platform-locale");
    if (stored === "en" || stored === "es") return stored;
  } catch {
    // storage unavailable — fall through to the browser language
  }
  try {
    const lang = (typeof navigator !== "undefined" ? navigator.language : "") || "";
    const tag = lang.toLowerCase();
    if (tag.startsWith("es")) return "es";
    if (tag.startsWith("en")) return "en";
  } catch {
    // no navigator — default
  }
  return DEFAULT_LOCALE;
}

interface I18nValue {
  locale: Locale;
  setLocale: (l: Locale) => void;
  t: (key: string, vars?: Vars) => string;
}

const I18nContext = createContext<I18nValue>({
  locale: DEFAULT_LOCALE,
  setLocale: () => {},
  t: (key) => key,
});

export function I18nProvider({ children }: { children: React.ReactNode }) {
  // DEFAULT_LOCALE ON BOTH SIDES, then detect in an effect. NEVER `detectLocale()`
  // in the initializer.
  //
  // This is the rule `Conversation.tsx` already carries, in as many words:
  // "Hydrated from localStorage in an effect, NEVER in the useState initializer".
  // It was applied there and not here, and the two diverged exactly as a
  // duplicated rule does.
  //
  // The old form guarded the ReferenceError (`typeof window === "undefined"`) and
  // not the hydration mismatch, which is the half that bites: the server has no
  // localStorage and no navigator, so it renders DEFAULT_LOCALE, while the
  // client's FIRST render called `detectLocale()`. Whenever a reader's detected
  // locale differs from the default — an `en` browser on a product whose default
  // is `es`, which is most of the world — every translated string on the page
  // mismatched and React discarded and re-rendered the whole tree. Measured live:
  //
  //     server: aria-label="Subir workbook PHPP — arrastra y suelta…"
  //     client: aria-label="Upload PHPP workbook — drag and drop…"
  //     "Hydration failed … this tree will be regenerated on the client"
  //
  // The cost of doing it correctly is one frame of the default locale before the
  // effect runs, and for the default reader there is not even that. The cost of
  // the old form was throwing away the server render on every single load.
  const [locale, setLocaleState] = useState<Locale>(DEFAULT_LOCALE);
  useEffect(() => {
    const detected = detectLocale();
    if (detected !== DEFAULT_LOCALE) setLocaleState(detected);
    document.documentElement.lang = detected === "es" ? "es" : "en";
  }, []);

  const setLocale = useCallback((l: Locale) => {
    setLocaleState(l);
    try {
      localStorage.setItem("platform-locale", l);
    } catch {
      // non-persistent mode — still applies for this session
    }
    document.documentElement.lang = l === "es" ? "es" : "en";
  }, []);

  const t = useCallback(
    (key: string, vars?: Vars) => translate(locale, key, vars),
    [locale],
  );

  const value = useMemo<I18nValue>(
    () => ({ locale, setLocale, t }),
    [locale, setLocale, t],
  );

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nValue {
  return useContext(I18nContext);
}
