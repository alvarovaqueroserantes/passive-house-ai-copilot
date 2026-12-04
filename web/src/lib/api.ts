/**
 * API client for the Passive House Copilot backend (http://127.0.0.1:8011).
 *
 * All streaming is consumed here and events are yielded as typed objects.
 * The client never invents a type — an unknown event.type is surfaced as an
 * error to the caller, not silently dropped.
 */
import type {
  BriefingResponse,
  CellResponse,
  ChunkedInitResult,
  ConversationDetail,
  ConversationSummary,
  EnergyBalanceResponse,
  GraphStatus,
  JobView,
  KnowledgeSaveIntent,
  PhppProject,
  PhppProjectDetail,
  ReasoningEffort,
  WebMode,
  ResolveProjectResult,
  StreamEvent,
  UploadResult,
} from "./types";

export type { ConversationSummary } from "./types";

/**
 * Where the backend is, resolved in this order:
 *
 * 1. `window.__PLATFORM_API_BASE__` — injected per request by the root layout from
 *    the server's `PLATFORM_API_BASE`. This is the production path: the value is a
 *    runtime variable, so one image serves dev and main, and Render (whose
 *    blueprints have no Docker build args) can supply it at all.
 * 2. `NEXT_PUBLIC_API_BASE` — compiled in. Kept for a build that wants the URL
 *    frozen, and for the Playwright suite.
 * 3. The local backend, which is what a developer means by "no configuration".
 *
 * Read through a function rather than a module constant because (1) only exists
 * once the document has been parsed.
 */
declare global {
  interface Window {
    __PLATFORM_API_BASE__?: string;
  }
}

function apiBase(): string {
  if (typeof window !== "undefined" && window.__PLATFORM_API_BASE__) {
    return window.__PLATFORM_API_BASE__;
  }
  return process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8011";
}

const KNOWN_EVENT_TYPES = new Set([
  "status", "reasoning", "text", "tool_call",
  "tool_result", "evidence", "error", "done",
]);

// ── helpers ───────────────────────────────────────────────────────────────────

/** The API's own origin. EXPORTED since 2026-09-01, for one caller and one
 *  reason: `SaveWorkbook` renders a real `<a href>` rather than fetching, and a
 *  RELATIVE href resolves against the PAGE's origin.
 *
 *  Found by an adversarial review, not by a person clicking it: in dev the
 *  frontend is :3001 and the API is :8011, so `/files/{id}/download` resolved to
 *  `http://localhost:3001/files/…` and 404'd. The single most important new
 *  feature in this batch, unreachable — which is the failure mode this repository
 *  keeps having and the reason the review was run before the gate. */
export function apiUrl(path: string): string {
  return `${apiBase()}${path}`;
}

/**
 * An HTTP error from the backend, carrying the real status code so callers can
 * branch on it (e.g. 404 "file not found" vs. a transient 5xx) instead of
 * pattern-matching the message string.
 */
export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/** POST/PATCH/DELETE with a JSON body (or none), same error-unwrapping as
 *  `jsonGet` — FastAPI's `{"detail": "..."}` wins over the raw response text. */
async function jsonWrite<T>(
  method: "POST" | "PATCH" | "DELETE",
  path: string,
  body?: unknown,
): Promise<T> {
  const res = await fetch(apiUrl(path), {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    let message = `${method} ${path} → ${res.status}`;
    try {
      const b = await res.clone().json();
      if (b && typeof b.detail === "string") message = b.detail;
    } catch {
      const text = await res.text().catch(() => "");
      if (text) message = text;
    }
    throw new ApiError(res.status, message);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

async function jsonGet<T>(path: string): Promise<T> {
  const res = await fetch(apiUrl(path), { cache: "no-store" });
  if (!res.ok) {
    // FastAPI's HTTPException bodies are {"detail": "..."} — prefer that
    // human-readable message over the raw response text.
    let message = `GET ${path} → ${res.status}`;
    try {
      const body = await res.clone().json();
      if (body && typeof body.detail === "string") message = body.detail;
    } catch {
      const text = await res.text().catch(() => "");
      if (text) message = text;
    }
    throw new ApiError(res.status, message);
  }
  return res.json() as Promise<T>;
}

// ── streaming ask ─────────────────────────────────────────────────────────────

export interface AskOptions {
  message: string;
  fileId?: string;
  /** Explicit multi-file grounding — beats `fileId` per the locked contract's
   *  precedence (file_ids > file_id > the conversation's project files). Not
   *  wired from any UI yet (Conversation.tsx, owned by another surface, only
   *  ever sends one file); typed here so a project-aware caller has it. */
  fileIds?: string[];
  conversationId?: string;
  title?: string;
  /** Per-turn reasoning effort (Harness vocabulary). Omitted = server knob
   *  PLATFORM_COPILOT_REASONING_EFFORT. */
  reasoningEffort?: ReasoningEffort;
  /** The reader's plan switch, as a LEVEL. `null` means "not known yet" and is
   *  OMITTED from the request; `false` is a real instruction and is sent. */
  planMode?: boolean | null;
  webMode?: WebMode;
  onEvent: (event: StreamEvent) => void;
  signal?: AbortSignal;
  /** Fired as soon as the response headers arrive with the X-Conversation-Id —
   *  the id is known long before the (2-6 min) stream closes, so the caller can
   *  persist it in the URL immediately for reload restore. NOTE: the backend
   *  is CORS-exposed (since 0d01274); cross-origin deployments still have
   *  findConversationId() below as a fallback. */
  onConversationId?: (cid: string) => void;
}

/**
 * Resolve the conversation id from GET /conversations.
 *
 * The backend titles every new conversation with the first message ([:60]), so
 * the newest title match for this message's prefix is the conversation this
 * turn just created. Fallback for deployments where the header path is
 * unavailable — the list title match still resolves the thread.
 */
export async function findConversationId(message: string): Promise<string | null> {
  // IT MUST NOT RECONSTRUCT THE SERVER'S TITLE RULE, and that is the whole fix.
  //
  // This probed with `message.trim().slice(0, 60)` and then required the stored
  // title to EQUAL it. The moment the server started cutting on a word boundary
  // and appending an ellipsis, the equality could never hold: measured over the
  // 110 real gold queries, **93/110 resolved before and 9/110 after** — every one
  // of the 101 messages longer than 60 characters failed, without exception.
  //
  //   probe : "How is summer overheating frequency assessed in Passive Hous"
  //   stored: "How is summer overheating frequency assessed in Passive…"
  //
  // `Conversation.tsx` polls this 8 times at 3 s intervals, so on a cross-origin
  // deployment — its stated purpose — that was 24 s of guaranteed-futile requests
  // ending in no conversation id.
  //
  // A client that re-derives a server-side truncation rule is coupled to a
  // constant it cannot see, and this is what that coupling costs. So: probe with
  // a SHORT prefix the server's rule cannot have altered, and match by PREFIX
  // rather than by equality — the title is a truncation of the message, whatever
  // shape the truncation takes.
  const text = message.trim();
  if (!text) return null;
  // Short enough to survive any plausible cut, long enough to be selective:
  // measured over the same 110 queries, 24-character prefixes are still all
  // distinct (0 collisions).
  const probe = text.slice(0, 24);
  const res = await fetch(
    apiUrl(`/conversations?q=${encodeURIComponent(probe)}&limit=10&sort=updated`),
    { cache: "no-store" },
  );
  if (!res.ok) return null;
  const list = (await res.json()) as Array<{ id: string; title?: string }>;
  const wanted = text.toLowerCase();
  const match = list.find((c) => {
    const stored = (c.title ?? "").trim().toLowerCase().replace(/\u2026$/, "").trim();
    return Boolean(stored) && wanted.startsWith(stored);
  });
  return match?.id ?? null;
}

/**
 * POST /ask and consume the NDJSON stream.
 * Returns the conversation id from the X-Conversation-Id header.
 */
export async function ask(opts: AskOptions): Promise<string> {
  const body: Record<string, unknown> = { message: opts.message };
  if (opts.fileId)        body.file_id         = opts.fileId;
  if (opts.fileIds && opts.fileIds.length) body.file_ids = opts.fileIds;
  if (opts.conversationId) body.conversation_id = opts.conversationId;
  if (opts.title)         body.title           = opts.title;
  if (opts.reasoningEffort) body.reasoning_effort = opts.reasoningEffort;
  // `typeof === "boolean"`, never truthiness. `false` is the instruction that
  // turns plan mode OFF and a truthy guard would drop it, so the switch could be
  // turned on and never off. `null` — "the thread's value has not come back yet"
  // — is the only value that must not travel.
  if (typeof opts.planMode === "boolean") body.plan_mode = opts.planMode;
  if (opts.webMode) body.web_mode = opts.webMode;

  const res = await fetch(apiUrl("/ask"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: opts.signal,
  });

  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`POST /ask → ${res.status}: ${text}`);
  }
  const contentType = res.headers.get("content-type") ?? "";
  const mediaType = contentType.split(";", 1)[0].trim().toLowerCase();
  if (mediaType !== "application/x-ndjson") {
    const text = await res.text().catch(() => "");
    throw new Error(`POST /ask returned ${contentType || "no content type"}: ${text}`);
  }
  if (!res.body) throw new Error("POST /ask returned no response stream.");

  const convId = res.headers.get("X-Conversation-Id") ?? "";
  if (convId) opts.onConversationId?.(convId);

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let eventCount = 0;
  let receivedDone = false;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() ?? "";
    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      let event: StreamEvent;
      try {
        event = JSON.parse(trimmed) as StreamEvent;
      } catch {
        // Malformed NDJSON line — surface as an error event, never drop silently
        opts.onEvent({
          type: "error",
          message: `Malformed stream line: ${trimmed.slice(0, 120)}`,
        });
        continue;
      }
      if (!KNOWN_EVENT_TYPES.has(event.type)) {
        // Unknown event type — surface rather than silently tolerate
        opts.onEvent({
          type: "error",
          message: `Unknown stream event type: ${event.type}`,
        });
        continue;
      }
      eventCount += 1;
      receivedDone ||= event.type === "done";
      opts.onEvent(event);
    }
  }
  if (buffer.trim()) {
    throw new Error("POST /ask stream ended with an incomplete NDJSON event.");
  }
  if (eventCount === 0) {
    throw new Error("POST /ask stream ended before any event was received.");
  }
  if (!receivedDone) {
    throw new Error("POST /ask stream ended before its done event was received.");
  }

  return convId;
}

// ── file upload ───────────────────────────────────────────────────────────────

const CHUNK_THRESHOLD = 8 * 1024 * 1024; // 8 MB — below the 10 MB simple limit

export async function uploadFile(
  file: File,
  onProgress?: (pct: number) => void,
): Promise<UploadResult> {
  if (file.size <= CHUNK_THRESHOLD) {
    return uploadSimple(file, onProgress);
  }
  return uploadChunked(file, onProgress);
}

async function uploadSimple(
  file: File,
  onProgress?: (pct: number) => void,
): Promise<UploadResult> {
  const fd = new FormData();
  fd.append("file", file);
  // NO PROGRESS IS REPORTED UNTIL THERE IS SOME.
  //
  // This used to call `onProgress(10)` here, before the request had sent a
  // single byte. Ten percent of nothing, on the COMMON path — `CHUNK_THRESHOLD`
  // is 8 MB and most workbooks are under it — displayed as a filled bar to a
  // reader who is waiting.
  //
  // `fetch` cannot report upload progress at all: there is no upload-side
  // `ProgressEvent`, which is precisely why the chunked path above exists and
  // can count chunks. So the honest report from here is silence until the
  // response lands, and an indeterminate state is the caller's to draw.
  //
  // This platform's first guardrail is that numbers come from tools and never
  // from prose. It applies to its own interface.
  const res = await fetch(apiUrl("/files/upload"), { method: "POST", body: fd });
  onProgress?.(100);
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`Upload failed (${res.status}): ${text}`);
  }
  return res.json() as Promise<UploadResult>;
}

/** What the server has actually received for an in-flight chunked session. */
export interface MissingChunks {
  session_id: string;
  file_name: string;
  total_chunks: number;
  received_count: number;
  missing_count: number;
  missing_chunks: number[];
  percentage: number;
}

/**
 * `GET /files/chunked-upload/{sid}/missing` — which chunks the server is still
 * waiting for.
 *
 * The endpoint has existed since the chunked path was written, its docstring
 * says "use this to resume an interrupted upload", and **nothing ever called
 * it**: a workbook that lost the connection at 90 % restarted from zero, ~10 MB
 * and all. That is the fourth read/write asymmetry in this repository.
 */
export function getMissingChunks(sessionId: string): Promise<MissingChunks> {
  return jsonGet<MissingChunks>(
    `/files/chunked-upload/${encodeURIComponent(sessionId)}/missing`,
  );
}

/** How many times a stalled upload re-consults the server before giving up. */
const CHUNK_RESUME_ATTEMPTS = 3;

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function uploadChunked(
  file: File,
  onProgress?: (pct: number) => void,
): Promise<UploadResult> {
  // Init
  const initRes = await fetch(apiUrl("/files/chunked-upload/init"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ file_name: file.name, total_size: file.size }),
  });
  if (!initRes.ok) {
    const t = await initRes.text().catch(() => "");
    throw new Error(`Chunked init failed (${initRes.status}): ${t}`);
  }
  const { session_id, chunk_size } = (await initRes.json()) as ChunkedInitResult;

  const totalChunks = Math.ceil(file.size / chunk_size);
  const every = Array.from({ length: totalChunks }, (_, i) => i);

  /** Indices still to send. On a stall this is REPLACED by the server's own
   *  answer: what the client believes it sent is a guess — a chunk can be in
   *  flight when the socket drops — and the session register is the fact. */
  let pending = every;
  let landed = 0;

  const sendChunk = async (index: number) => {
    const start = index * chunk_size;
    const fd = new FormData();
    fd.append("file", file.slice(start, start + chunk_size), file.name);
    const res = await fetch(
      apiUrl(`/files/chunked-upload/${session_id}/chunk?chunk_index=${index}`),
      { method: "POST", body: fd },
    );
    if (!res.ok) {
      const t = await res.text().catch(() => "");
      throw new Error(`Chunk ${index} failed (${res.status}): ${t}`);
    }
  };

  for (let attempt = 0; ; attempt++) {
    let failure: unknown = null;
    for (const index of pending) {
      try {
        await sendChunk(index);
        landed += 1;
        // 90 % is the ceiling for the transfer; `complete` owns the last 10 %.
        onProgress?.(Math.round((landed / totalChunks) * 90));
      } catch (e) {
        // Stop the pass. What is still outstanding is not inferred from here —
        // the server is asked below.
        failure = e;
        break;
      }
    }
    if (failure === null) break;
    if (attempt >= CHUNK_RESUME_ATTEMPTS) throw failure;

    await sleep(400 * 2 ** attempt);

    // Ask what actually arrived rather than assuming. If the session itself is
    // gone (expired, or never existed) there is nothing to resume, so the
    // original transfer failure is the honest error to surface — the probe
    // failing is a consequence, not the cause.
    let missing: MissingChunks;
    try {
      missing = await getMissingChunks(session_id);
    } catch {
      throw failure;
    }
    const outstanding = new Set(missing.missing_chunks);
    pending = every.filter((i) => outstanding.has(i));
    landed = totalChunks - pending.length;
    onProgress?.(Math.round((landed / totalChunks) * 90));
    if (pending.length === 0) break; // it all arrived after all
  }

  // Complete
  const completeRes = await fetch(
    apiUrl(`/files/chunked-upload/${session_id}/complete`),
    { method: "POST" },
  );
  if (!completeRes.ok) {
    const t = await completeRes.text().catch(() => "");
    throw new Error(`Chunked complete failed (${completeRes.status}): ${t}`);
  }
  onProgress?.(100);
  return completeRes.json() as Promise<UploadResult>;
}

// ── conversation restore ───────────────────────────────────────────────────────

// ── conversation threads ───────────────────────────────────────────────────────
//
// The backend has had full CRUD for conversations since before the rebuild; the
// client only ever used it to resolve an id by title, so in practice there was
// one thread and no way to start a second (Alvaro, 2026-08-23). These four calls
// are what a thread list needs. Every one of them is scoped server-side to the
// caller's identity — a conversation someone else owns is a 404, not a filtered
// row — so the client never has to reason about who owns what.

/**
 * GET /conversations — the caller's own threads, most recently used first.
 *
 * `query`, when non-blank, is sent as `q=`. **The endpoint has accepted `q=`
 * since before the rebuild and nothing ever let a person use it** (census,
 * 2026-08-27): `main.py`'s `list_conversations` declares it,
 * `conversations.search_conversations` implements it owner-scoped and
 * parameterised, and the only caller in this file was `findConversationId`
 * above — which uses `q=` to resolve ONE id by exact title after a turn, never
 * to search. So the parameter was reachable and the FEATURE was not. That is
 * the third read/write asymmetry in this repository (two write-only columns,
 * three `/jobs` routes with no frontend caller, and this one).
 * ConversationList.tsx is the reader it was waiting for.
 *
 * `q` is matched server-side as a **literal, case-insensitive substring of the
 * title** — not a pattern language. `%`, `_` and `\` mean a percent sign, an
 * underscore and a backslash (`conversations._like_contains` escapes them and
 * the SQL declares `ESCAPE '\'`; the two are one unit). That matters for THIS
 * product's vocabulary — `100%` and `snake_case` are things its users type.
 * Nothing here re-escapes: `encodeURIComponent` is transport encoding only, so
 * `%` travels as `%25` and arrives as one percent sign.
 *
 * A blank or whitespace-only `query` omits the parameter entirely rather than
 * sending `q=`. The server treats both alike (`if query:` is falsy for `""`),
 * but a URL carrying no filter is the honest wire form of "no filter", and it
 * keeps the plain-list request byte-identical to what it was before this
 * parameter existed — so ProjectSidebar's `listConversations(100)` is provably
 * unchanged by this edit.
 */
export function listConversations(limit = 50, query?: string): Promise<ConversationSummary[]> {
  const q = (query ?? "").trim();
  return jsonGet<ConversationSummary[]>(
    `/conversations?sort=updated&limit=${limit}` + (q ? `&q=${encodeURIComponent(q)}` : ""),
  );
}

/** PATCH /conversations/{cid} — rename. */
export async function renameConversation(cid: string, title: string): Promise<void> {
  const res = await fetch(apiUrl(`/conversations/${encodeURIComponent(cid)}`), {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });
  if (!res.ok) throw new Error(`rename failed (${res.status})`);
}

export interface WorkbookArtefact {
  file_id: string;
  filename: string;
  bytes: number;
  content_sha: string;
  written: { ref: string; before: unknown; after: unknown }[];
  refused: { ref?: string; cell?: string; code?: string; reason?: string; anchor?: string }[];
  parts_copied: number;
  parts_total: number;
  full_calc_on_load: boolean;
  note: string;
  download_url: string;
}

/** POST /files/{id}/artefact — the customer's workbook with the change applied.
 *
 *  Their OWN file: nearly all of the reference workbook's 551 zip parts come
 *  across byte-for-byte, charts and print layouts included, because the
 *  deliverable is written surgically into the original bytes rather than
 *  round-tripped. The exact count is conditional on how many SHEETS the change
 *  touched and is returned per build as `parts_copied`/`parts_total`.
 *
 *  Slow — the real write path runs, which is tens of seconds on a full PHPP
 *  workbook — so the caller shows a pending state rather than assuming this
 *  returns quickly. No recalculation happens: only input cells are written and the
 *  workbook recalculates itself when opened. */
export async function buildWorkbookArtefact(
  fileId: string,
  changes: Record<string, unknown>,
  /** Write slots the MEASUREMENT excluded — `slot_diagnosis.breaking` from the
   *  recalc payload this card is showing.
   *
   *  Sent so the file matches the number beside the button BY CONSTRUCTION. The
   *  server skips known-breaking slots from a process-global cache, so an artefact
   *  built in a cold process would otherwise write the very slot the measurement
   *  left alone — and hand the customer a workbook that recalculates into the
   *  state the platform refused to measure. */
  skipTargets: string[] = [],
): Promise<WorkbookArtefact> {
  const res = await fetch(apiUrl(`/files/${encodeURIComponent(fileId)}/artefact`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ changes, skip_targets: skipTargets }),
  });
  if (!res.ok) {
    // 422 is a REFUSAL with a reason — every one of the builder's refusals names
    // what is wrong and what to do instead — so it is surfaced, not swallowed.
    let detail = "";
    try {
      detail = String(((await res.json()) as { detail?: unknown }).detail ?? "");
    } catch {
      /* a non-JSON error body; the status is all there is */
    }
    throw new ApiError(res.status, detail || `artefact failed (${res.status})`);
  }
  return (await res.json()) as WorkbookArtefact;
}

/** DELETE /conversations/{cid} — removes the thread and its messages. */
export async function deleteConversation(cid: string): Promise<void> {
  const res = await fetch(apiUrl(`/conversations/${encodeURIComponent(cid)}`), {
    method: "DELETE",
  });
  if (!res.ok && res.status !== 404) throw new Error(`delete failed (${res.status})`);
}

/** GET /conversations/{cid} — full thread for reload restore. Every message
 *  carries {role, content, reasoning, tool_calls, usage, ledger} (`StoredMessage`,
 *  types.ts — fixed for test 7, conversation 787d964f7cff: until then a turn's
 *  ledger was never persisted anywhere, so a reloaded thread could render an
 *  answer's text but not re-show a single thing it cited). The reload-restore
 *  effect in Conversation.tsx rebuilds a replayed turn's evidence table, lane
 *  badges, disclaimer and "Continue" state from `usage`/`ledger` the same way
 *  the live `done` handler builds them from the wire.
 *
 *  Two things are still NOT persisted as such, by design: the `lanes` counts
 *  dict and the disclaimer string. Only the lane counts are cheap to re-derive
 *  — they are a pure fold over `ledger` (`laneCountsFromLedger`), so a stored
 *  copy would be one more place for the two to drift apart. The disclaimer is
 *  NOT derived the same way: it is a hand-copied duplicate of
 *  ai-svc/app/toolkit.py's `DISCLAIMER` constant shown under the precondition
 *  the backend gates the real one on (see Conversation.tsx's `FILE_DISCLAIMER`)
 *  — a known, documented duplication, not a derivation, kept only until the
 *  backend persists the string itself (or echoes it back on `usage`, which
 *  Conversation.tsx already prefers when present). */
export function getConversation(cid: string): Promise<ConversationDetail> {
  return jsonGet<ConversationDetail>(`/conversations/${encodeURIComponent(cid)}`);
}

/** Read the durable approval state, including receipts after a reload. */
export function getKnowledgeSaveIntents(cid: string): Promise<KnowledgeSaveIntent[]> {
  return jsonGet<{ intents: KnowledgeSaveIntent[] }>(
    `/conversations/${encodeURIComponent(cid)}/knowledge-saves`,
  ).then((result) => result.intents);
}

/** The browser can approve only the immutable version it displayed. Ownership,
 * source text, source URL and scope are resolved and authorized on the server. */
export function confirmKnowledgeSave(cid: string, intentId: string, intentVersion: string): Promise<KnowledgeSaveIntent> {
  return jsonWrite<{ intent: KnowledgeSaveIntent }>("POST",
    `/conversations/${encodeURIComponent(cid)}/knowledge-saves/${encodeURIComponent(intentId)}/confirm`,
    { intent_version: intentVersion },
  ).then((result) => result.intent);
}

export function cancelKnowledgeSave(cid: string, intentId: string, intentVersion: string): Promise<KnowledgeSaveIntent> {
  return jsonWrite<{ intent: KnowledgeSaveIntent }>("POST",
    `/conversations/${encodeURIComponent(cid)}/knowledge-saves/${encodeURIComponent(intentId)}/cancel`,
    { intent_version: intentVersion },
  ).then((result) => result.intent);
}

// ── jobs ──────────────────────────────────────────────────────────────────────

/** Ask the backend for one long-running job by name.
 *
 * The comment further up this file counted "three `/jobs` routes with no
 * frontend caller" as one of this repository's read/write asymmetries. It was
 * worse than that: there was no way to START a job either — `submit` takes a
 * Python closure and a request cannot carry one, so every job row in production
 * was a side effect of uploading a workbook.
 *
 * This is the first caller of the first writable one. `name` must be a type the
 * server's registry knows (today: exactly `graph_compile`); anything else is a
 * 400 before anything is scheduled, and a second job for a workbook that already
 * has one is a 409 — the workbook lane is one worker holding one session slot,
 * so a retry pressed twice would cost everybody else's uploads 140 seconds. */
export function startJob(name: string, args: Record<string, unknown> = {}): Promise<JobView> {
  return jsonWrite<JobView>("POST", "/jobs", { name, args });
}

/** Start a complete copilot turn as a durable background job.
 *
 * The HTTP response contains only the conversation and job ids.  The model and
 * tools may run for as long as the worker needs; callers should poll
 * `getJob`/`getJobOutput` instead of keeping the streaming request open. */
export interface AgentJobOptions {
  message: string;
  conversationId?: string;
  fileId?: string;
  fileIds?: string[];
  title?: string;
  reasoningEffort?: ReasoningEffort;
  planMode?: boolean | null;
  webMode?: WebMode;
}

export interface AgentJobStart {
  conversation_id: string;
  job: JobView;
}

export function startAgentJob(options: AgentJobOptions): Promise<AgentJobStart> {
  return jsonWrite<AgentJobStart>("POST", "/ask/jobs", {
    message: options.message,
    conversation_id: options.conversationId,
    file_id: options.fileId,
    file_ids: options.fileIds,
    title: options.title,
    reasoning_effort: options.reasoningEffort,
    plan_mode: options.planMode,
    web_mode: options.webMode,
  });
}

export function getJob(jobId: string): Promise<JobView> {
  return jsonGet<JobView>(`/jobs/${encodeURIComponent(jobId)}`);
}

export interface JobOutput {
  job_id: string;
  status: JobView["status"] | null;
  waited_ms: number;
  output: string;
}

export interface JobList {
  jobs: JobView[];
  runner?: Record<string, unknown>;
}

/** List durable jobs for one conversation. This is the recovery boundary used
 * by the conversation UI after a reload or a dropped network connection. */
export function listJobs(options: {
  conversationId?: string;
  status?: JobView["status"][];
  limit?: number;
} = {}): Promise<JobList> {
  const params = new URLSearchParams();
  if (options.conversationId) params.set("conversation_id", options.conversationId);
  if (options.status?.length) params.set("status", options.status.join(","));
  if (options.limit) params.set("limit", String(options.limit));
  const query = params.toString();
  return jsonGet<JobList>(`/jobs${query ? `?${query}` : ""}`);
}

export function getJobOutput(jobId: string, timeoutMs = 0): Promise<JobOutput> {
  return jsonGet<JobOutput>(
    `/jobs/${encodeURIComponent(jobId)}/output?timeout_ms=${encodeURIComponent(timeoutMs)}`,
  );
}

/** Cooperative cancellation: the worker stops at its next safe event boundary. */
export function requestJobCancel(jobId: string): Promise<JobView> {
  return jsonWrite<JobView>("POST", `/jobs/${encodeURIComponent(jobId)}/cancel-request`);
}

/** Stop a job that has not started yet. A running job answers 409, on purpose:
 *  nothing can interrupt a job body, and a cancel that cannot cancel would be
 *  believed. */
export function cancelJob(jobId: string): Promise<JobView> {
  return jsonWrite<JobView>("POST", `/jobs/${encodeURIComponent(jobId)}/cancel`);
}

// ── graph status ───────────────────────────────────────────────────────────────

/** How long a graph status may be reused. Just under the 3 s both pollers run
 *  at, so within any one of their ticks at most one request leaves the browser
 *  and neither ever waits longer for an answer than it already did. */
export const GRAPH_STATUS_TTL_MS = 2500;

const graphStatusCache = new Map<string, { at: number; value: GraphStatus }>();
const graphStatusInFlight = new Map<string, Promise<GraphStatus>>();

/** Drop the memo — for tests, and for a caller that must see the server now. */
export function clearGraphStatusCache(): void {
  graphStatusCache.clear();
  graphStatusInFlight.clear();
}

/**
 * Compile progress for a workbook — memoised, because two independent loops ask
 * for it on the same 3 s timer.
 *
 * MEASURED, and it is the one number here that a real user can feel. `page.tsx`
 * polls this to drive the shell's readiness chip and `Briefing.tsx` polls it to
 * drive the compile screen; both mount during a compile and both run at 3 s, so
 * a single tab compiling a workbook made **40 requests a minute**. The backend
 * rate-limits **90 per minute per client IP** — `--workers 1`, no Redis, so the
 * in-memory limiter is exact rather than approximate. One user therefore spent
 * 44 % of the bucket, two behind one office NAT spent 89 %, and the third got
 * HTTP 429. A compile takes ~88 s and can exceed 120.
 *
 * The fix belongs here rather than in the components. Lifting the poll into
 * shared state would restructure the two busiest surfaces in the app to save the
 * same requests; deduping at the boundary leaves both loops exactly as they are
 * and simply stops the second one reaching the network. Two things do that: an
 * in-flight promise, so simultaneous askers share one request, and a TTL just
 * under the tick, so staggered askers do too. 40/min becomes 20/min.
 *
 * The cache is keyed by file and holds one small object per workbook opened in
 * the session; stale entries are dropped on write rather than left to grow.
 */
export function getGraphStatus(fileId: string): Promise<GraphStatus> {
  const now = Date.now();
  const hit = graphStatusCache.get(fileId);
  if (hit && now - hit.at < GRAPH_STATUS_TTL_MS && now >= hit.at) {
    return Promise.resolve(hit.value);
  }
  const flying = graphStatusInFlight.get(fileId);
  if (flying) return flying;

  const request = jsonGet<GraphStatus>(
    `/files/graph-status?file_id=${encodeURIComponent(fileId)}`,
  )
    .then((value) => {
      // Evict every other file's entry: only one workbook is attached at a time,
      // so anything else is a workbook the reader has already moved on from.
      graphStatusCache.clear();
      graphStatusCache.set(fileId, { at: Date.now(), value });
      return value;
    })
    .finally(() => {
      // Failures are NOT memoised: the next tick must be free to ask again,
      // which is exactly what a poller waiting out a restart needs.
      graphStatusInFlight.delete(fileId);
    });

  graphStatusInFlight.set(fileId, request);
  return request;
}

/** The server's read of an ALREADY-uploaded workbook — the same `preview` the
 *  upload response carried.
 *
 *  It exists because the upload response is not a durable source for it. That
 *  preview describes the file that was just uploaded, and the shell re-points
 *  its workbook from the sidebar and from `?file=` on reload, neither of which
 *  is an upload. Without this route the receipt either describes the WRONG
 *  workbook or silently disappears — see `uploadPreview` in `app/page.tsx`. */
export function getFilePreview(fileId: string): Promise<Record<string, unknown>> {
  return jsonGet<{ preview: Record<string, unknown> }>(
    `/files/${encodeURIComponent(fileId)}/preview`,
  ).then((r) => r.preview);
}

// ── briefing ──────────────────────────────────────────────────────────────────

export function getBriefing(fileId: string): Promise<BriefingResponse> {
  return jsonGet<BriefingResponse>(`/files/${encodeURIComponent(fileId)}/briefing`);
}

// ── cell inspector ─────────────────────────────────────────────────────────────

export function getCell(
  fileId: string,
  coordinate: string,
  depth = 6,
): Promise<CellResponse> {
  return jsonGet<CellResponse>(
    `/files/${encodeURIComponent(fileId)}/cell` +
      `?coordinate=${encodeURIComponent(coordinate)}&depth=${depth}`,
  );
}

// ── energy balance ─────────────────────────────────────────────────────────────

export function getEnergyBalance(fileId: string): Promise<EnergyBalanceResponse> {
  return jsonGet<EnergyBalanceResponse>(
    `/files/${encodeURIComponent(fileId)}/energy-balance`,
  );
}

// ── status / health ────────────────────────────────────────────────────────────

export function getStatus(): Promise<Record<string, unknown>> {
  return jsonGet<Record<string, unknown>>("/status");
}

// ── PHPP projects (ai-svc/app/phpp_projects.py) ─────────────────────────────────
//
// A workbook's project — NOT ai-svc/app/projects.py's unrelated saved-design
// concept (dead, pre-rebuild studio; do not confuse the two, per the locked
// contract). Every route here is owner-scoped server-side, same as
// /conversations above: another owner's project is a 404, not a filtered row.

/** GET /phpp-projects — every project this owner has, most recently used first. */
export function listPhppProjects(limit = 100): Promise<PhppProject[]> {
  return jsonGet<PhppProject[]>(`/phpp-projects?limit=${limit}`);
}

/** GET /phpp-projects/{pid} — the project, its files, and its conversations. */
export function getPhppProject(pid: string): Promise<PhppProjectDetail> {
  return jsonGet<PhppProjectDetail>(`/phpp-projects/${encodeURIComponent(pid)}`);
}

/** PATCH /phpp-projects/{pid} — rename. Defaults to the workbook filename on
 *  creation; this is how a user gives it a project name of their own. */
export function renamePhppProject(pid: string, name: string): Promise<{ id: string; name: string }> {
  return jsonWrite("PATCH", `/phpp-projects/${encodeURIComponent(pid)}`, { name });
}

/** DELETE /phpp-projects/{pid} — the project row and its file links go; its
 *  conversations are DETACHED (project_id → NULL), never deleted, so a
 *  project delete cannot silently take a thread's history with it. */
export function deletePhppProject(
  pid: string,
): Promise<{ deleted: boolean; detached_conversations: number }> {
  return jsonWrite("DELETE", `/phpp-projects/${encodeURIComponent(pid)}`);
}

/** POST /phpp-projects/resolve — the dedup entry point. Not on the normal
 *  single-file upload path (that resolves server-side inside /files/upload
 *  and returns project_id/project_created directly, see UploadResult); this
 *  is here for a multi-file "reason across these workbooks" project, and for
 *  completeness against the locked contract's five HTTP routes. */
export function resolvePhppProject(
  fileIds: string[],
  nameHint?: string,
): Promise<ResolveProjectResult> {
  const body: Record<string, unknown> = { file_ids: fileIds };
  if (nameHint) body.name_hint = nameHint;
  return jsonWrite("POST", "/phpp-projects/resolve", body);
}

// ── the turn trace (Wave 3 / U7) ───────────────────────────────────────────────
//
// WHERE THESE TYPES LIVE, and why it is here rather than in types.ts. types.ts
// says in its own header that it is "the one place wire shapes live", and these
// two belong there. They are declared here because types.ts had another writer
// in this same cycle and the house rule is one writer per file; moving them is a
// pure cut-and-paste plus a `export type { … } from "./types"` line, and nothing
// about the shapes needs to change when someone does it.

/** One row of `turn_events`, exactly as `conversations._row_to_turn_event`
 *  builds it — not the NDJSON `tool_call`/`tool_result` events, which are a
 *  different shape and carry the payload `data` this does not.
 *
 *  Every nullable field below is nullable in the DATABASE and comes back as
 *  `null`, not omitted — the opposite convention to `events.py`, which drops an
 *  unsupplied optional field rather than emitting `null`. That is why these are
 *  `T | null` and the wire events' equivalents are `T?`; do not "harmonise" them.
 *
 *  `t_start`/`t_end` are epoch **seconds**, float (`time.time()` in brain.py),
 *  matching `ToolCallEvent.t` and NOT `ToolResultEvent.ms`. A row's own duration
 *  is `(t_end - t_start) * 1000` ms, and `t_end` is `null` for the boundaries
 *  that have no end (`turn/start`, `round/start`) — which is a fact about the
 *  row, not a zero. */
export interface TurnTraceEvent {
  id: string;
  conversation_id: string;
  /** The assistant message this turn produced. NULL until
   *  `bind_turn_events_to_message` runs at the END of the turn, so a turn still
   *  in flight has rows with no message — which is the window the log exists for. */
  message_id: string | null;
  turn_id: string;
  /** Order WITHIN the turn, assigned by the emitter. Tool futures complete out
   *  of order, so insertion order is not turn order and this is. */
  seq: number;
  /** The agent loop's round index, or `null` for a turn-level boundary. */
  round: number | null;
  /** `turn/start` | `round/start` | `tool/call` | `tool/result` |
   *  `compaction/prune` | `compaction/summary` | `turn/end`. Typed `string`
   *  rather than a union for the same reason `ToolResultEvent.code` is: this is
   *  free text out of a SQLite column that nothing on the way here validates,
   *  and a type that cannot represent an unknown value turns a fallback into a
   *  compile error. */
  type: string;
  /** The tool's name on a `tool/*` row; `null` on every other type. */
  name: string | null;
  t_start: number;
  t_end: number | null;
  /** NULL means "this boundary has no pass/fail" (a round start), which is not
   *  the same fact as `false`. */
  ok: boolean | null;
  code: string | null;
  /** One line of free text about the row — a clipped summary, a refusal, an
   *  `answer_source`, or `_compaction_card`'s "est." line. NOT `CardKind`: the
   *  `turn_events.card` column predates the wire's card key and keeps its own
   *  meaning (frozen contract, decision 1). Never parse it; print it. */
  card: string | null;
  meta: Record<string, unknown>;
  refs: unknown[];
}

/** The `/conversations/{cid}/trace` envelope. An object, never a bare list, so
 *  `truncated` — and a `next` cursor when one is needed — have somewhere to live. */
export interface TurnTraceResponse {
  conversation_id: string;
  /** Which form was served: `"turn"` for one turn (the default), or
   *  `"conversation"` for the bounded `whole=true` read. Reported rather than
   *  assumed, because an explicit `turn_id` wins over `whole`. */
  scope: "turn" | "conversation";
  turn_id: string | null;
  turns: number;
  truncated: boolean;
  /** `settings.TURN_EVENTS`. Distinguishes the two zeroes: no rows because the
   *  log is switched off, versus no rows for this turn. A client must not
   *  collapse them — saying "logging is off" about a pruned turn is a fabricated
   *  diagnosis. */
  enabled: boolean;
  events: TurnTraceEvent[];
}

/** GET /conversations/{cid}/trace?turn_id={id} — ONE turn's boundaries off disk.
 *
 *  `turnId` is REQUIRED here even though the route defaults it, and that is the
 *  point of this signature. The route's default is "the latest turn of this
 *  conversation"; a UI asking on behalf of a turn the user is looking at would
 *  then silently receive a different turn's trace whenever that turn is not the
 *  newest. The caller must know which turn it is asking about, and the route's
 *  own measurement is the other half of the reason: the unqualified
 *  whole-conversation form measures 2,036,982 B / 78.20 ms against 21,365 B /
 *  6.28 ms for one turn through the full ASGI stack (main.py, TRACE_MAX_EVENTS).
 *
 *  A turn with no rows is **200 with an empty list**, not a 404 — retention
 *  deletes old turns by design and `PLATFORM_TURN_EVENTS` off means none were ever
 *  written. An instrument that is off, or that has forgotten, is not an error,
 *  so callers must render the empty case rather than treat it as a failure. */
export function getTurnTrace(cid: string, turnId: string): Promise<TurnTraceResponse> {
  return jsonGet<TurnTraceResponse>(
    `/conversations/${encodeURIComponent(cid)}/trace` +
      `?turn_id=${encodeURIComponent(turnId)}`,
  );
}
