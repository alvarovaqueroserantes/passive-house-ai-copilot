/**
 * Surface 2 — Conversation (primary surface).
 *
 * Renders the NDJSON stream with strict event typing per events.py.
 * Layout:
 *   - reasoning  → visually separate channel (collapsible "Thinking" strip)
 *   - tool_call  → narrated with real nouns from args, never "Analyzing…"
 *   - tool_result→ narrated with outcome
 *   - text       → answer card (structured: verdict → number → bullets → evidence)
 *   - evidence   → refs that just became citable are MERGED into the turn's
 *                  ledger, so a citation resolves mid-stream (see the case)
 *   - done       → the authoritative final ledger REPLACES it
 *
 * The client never renders a citation the backend has not put in a ledger —
 * the streaming one while the answer is arriving, the `done` one thereafter.
 */
"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  ask,
  getConversation,
  getJob,
  listJobs,
  requestJobCancel,
  startAgentJob,
} from "@/lib/api";
import type {
  DoneEvent,
  EvidenceEvent,
  EvidenceRef,
  ReasoningEffort,
  WebMode,
  ReasoningEvent,
  Stage,
  StatusEvent,
  StreamEvent,
  ToolCallEvent,
  ToolResultEvent,
  JobView,
} from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import type { RailItem } from "@/components/Rail";
import type { LiveTurnState } from "@/components/LiveTurn";
import { AssistantBubble } from "./conversation/AssistantBubble";
import { Composer } from "./conversation/Composer";
import { KnowledgeSavePanel } from "./conversation/KnowledgeSavePanel";
import { ArrowDown, MessageSquare } from "lucide-react";
import { useLiveEdge } from "./conversation/use-live-edge";
import { Button, EmptyState } from "@/components/ui";
// Four names left this import when `replayTurns` moved the whole rebuild into
// `replay.ts` (F5.13). They stayed as dead imports until ESLint arrived and said
// so, which is a fair summary of what a linter is for.
import { replayTurns } from "./conversation/replay";
import {
  newTurn,
  serverTurnIdFrom,
  usageOrUndefined,
  type PendingQuestion,
  type Turn,
} from "./conversation/turn-model";
import { UserBubble } from "./conversation/UserBubble";

// Re-exported so `app/page.tsx`'s `import { Conversation, type PendingQuestion }
// from "@/components/Conversation"` is untouched by the move.
export type { PendingQuestion };

// ── Main component ─────────────────────────────────────────────────────────────

interface ConversationProps {
  /** Absent in knowledge-only mode — the platform must be useful with or
   *  without an attached workbook. `ask()` omits file_id from the request
   *  body whenever this is falsy. */
  fileId?: string;
  initialQuestion?: PendingQuestion;
  onCoordinateClick: (coordinate: string) => void;
  /** Open a tool result in the right rail (P4). Optional: a surface with no
   *  rail simply does not pass one, and the control is absent rather than inert. */
  onOpenInRail?: (item: RailItem) => void;
  /** Conversation id restored from the URL (?conversation=) — prior turns are
   *  replayed from GET /conversations/{cid} on mount so a reload does not
   *  wipe the thread. */
  initialConversationId?: string;
  /** Reports the (new or cleared) conversation id so the parent can persist it
   *  in the URL for reload restore. */
  onConversationId?: (cid: string | null) => void;
  /** Called when a turn finishes, so the sidebar's thread list can re-sort and
   *  pick up the title the first question generated. The summary lets a host
   *  identify a background answer without scraping rendered text. */
  onTurnComplete?: (summary?: { title?: string; conversationId?: string }) => void;
  /** THE DROP TARGET, for the empty state of a thread with no workbook.
   *
   *  Conversation is the home surface — `page.tsx` opens on it — and the
   *  Briefing that used to hold the welcome screen is nav-disabled until a file
   *  exists. So this is the surface a reader without a workbook actually lands
   *  on, and it was the one surface with no way to attach one: the only control
   *  was a 215x311px block in the sidebar, 31% of its height, while 1,632px of
   *  main surface said nothing about it.
   *
   *  Rendered only when there is NO fileId and NO turns, so exactly one
   *  `<input type="file">` is ever in the tree — the smoke suite drives it with
   *  `setInputFiles` and the Spanish projection asserts the count is 1. */
  uploader?: React.ReactNode;
  /** Reports the turn in flight, or `null` between turns (P6).
   *
   *  The shell renders it in the top bar so a reader on ANY surface can see
   *  that a turn is running and stop it. It is a REPORT, not a second source of
   *  truth: `stage` is the same `status` event the phase strip renders, and
   *  `stop` is the same `AbortController` the composer's button holds. */
  onLiveTurn?: (live: LiveTurnState | null) => void;
}

export function Conversation({
  fileId,
  initialQuestion,
  onCoordinateClick,
  onOpenInRail,
  initialConversationId,
  onConversationId,
  onTurnComplete,
  onLiveTurn,
  uploader,
}: ConversationProps) {
  const { t } = useI18n();
  const [turns, setTurns] = useState<Turn[]>([]);
  const turnsRef = useRef<Turn[]>([]);
  useEffect(() => {
    turnsRef.current = turns;
  }, [turns]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [knowledgeRevision, setKnowledgeRevision] = useState(0);
  /** The last stage the AGENT reported for the turn in flight (P6).
   *
   *  Component state rather than a read off the turn object, because the shell
   *  needs it and the turn list is not what the shell renders. It is the same
   *  `status` event `PhaseStrip` draws from, so the top bar and the strip can
   *  never disagree about what the agent is doing. */
  const [liveStage, setLiveStage] = useState<Stage | undefined>();
const [conversationId, setConversationId] = useState<string | undefined>();
  // Per-turn reasoning effort (Harness vocabulary off|low|high|max), persisted
  // so the user's preference survives reloads — sent on every POST /ask.
  // Hydrated from localStorage in an effect, NEVER in the useState initializer:
  // Next SSR-renders client components too, and localStorage on the server is a
  // ReferenceError (caught live: the first build 500'd exactly there).
  const [reasoningEffort, setReasoningEffort] = useState<ReasoningEffort>("high");
  const [webMode, setWebMode] = useState<WebMode>("off");
  // The plan switch, as a LEVEL. NOT localStorage, unlike `reasoningEffort` above:
  // plan mode is a property of the CONVERSATION and the server owns it. A
  // per-browser copy would disagree with the thread the moment the reader opened
  // a second one.
  //
  // `null` MEANS "there is a stored value and we have not read it yet", and it
  // closes an unsafe race: a turn sent before the replay fetch resolves lands in
  // the same thread, and `initialQuestion` auto-sends from an effect, so an
  // initial `false` would turn an EXISTING thread's plan mode off with no human
  // touching the switch.
  //
  // A FRESH THREAD HAS NOTHING TO READ, and starting it at `null` there was the
  // defect. `null` renders the switch disabled, so on the primary path — open the
  // app, attach a workbook, ask — the control was greyed out until the reader
  // completed a turn and clicked the thread in the sidebar. Four independent
  // reviewers found it, and the commit that added the switch is titled "the mode
  // that was fully built and had no door".
  const [planMode, setPlanMode] = useState<boolean | null>(
    initialConversationId ? null : false);
  // The thread's project, learned from the replay. `fileId` alone is not enough —
  // selecting a thread from the project sidebar sets the conversation id and
  // nothing else, while the server still grounds the turn on the project files.
  const [projectId, setProjectId] = useState<string | null>(null);
  // DERIVED, not a third piece of state. It was `useState(false)` written only
  // inside the replay effect, which is why it was false forever on a new thread.
  const planVisible = Boolean(fileId || projectId);

  // THE STANDING PLAN'S OWN STATE — `presented` means one is waiting on the
  // reader. The server has computed this on every conversation GET since plan
  // mode landed and `types.ts` has declared it just as long; NO COMPONENT READ
  // IT. `main.py`'s own comment says what it was for: "a reader returning to a
  // thread must be able to see that a plan is waiting on them, not just that the
  // mode is on." That sentence describes a behaviour the product did not have —
  // the sixth built-and-unreachable mechanism this batch has turned up.
  //
  // It is a REPLAY fact, not a live one: cleared the moment a new turn starts,
  // because after that the live stream is the truth and a stale "waiting on you"
  // is worse than none.
  const [planStatus, setPlanStatus] = useState("");
  useEffect(() => {
    try {
      const v = localStorage.getItem("arx.reasoningEffort");
      if (v === "off" || v === "low" || v === "high" || v === "max") setReasoningEffort(v);
    } catch { /* private mode / non-browser */ }
  }, []);
  const abortRef = useRef<AbortController | null>(null);
  const activeJobRef = useRef<{
    jobId: string;
    conversationId: string;
    assistantId: string;
    title?: string;
  } | null>(null);
  const pollGenerationRef = useRef(0);
  const stopTurn = useCallback(() => {
    const job = activeJobRef.current;
    if (job) {
      // Cancellation is cooperative: keep polling until the worker records
      // `cancelled`, so a late answer can never be mistaken for a retryable
      // transport failure.
      void requestJobCancel(job.jobId).catch(() => undefined);
      return;
    }
    abortRef.current?.abort();
  }, []);

  // ── P6: report the in-flight turn to the shell ─────────────────────────────
  //
  // Through a ref so the effect below depends on the STATE only. A callback
  // prop in the dependency array would re-run this on every parent render, and
  // an unstable one would loop; the shell should not have to memoise to avoid
  // that.
  const liveRef = useRef(onLiveTurn);
  liveRef.current = onLiveTurn;

  useEffect(() => {
    liveRef.current?.(
      streaming ? { stage: liveStage, stop: stopTurn } : null,
    );
  }, [streaming, liveStage, stopTurn]);

  // The conversation host keeps this component mounted while the reader opens
  // another thread, so a mid-stream turn can continue and report completion to
  // the shell even when this instance is temporarily hidden.
  useEffect(() => () => liveRef.current?.(null), []);
  useEffect(() => () => {
    // A durable job must survive a hidden/unmounted conversation. Only stop
    // this component's poller from applying late state updates.
    pollGenerationRef.current += 1;
  }, []);
  /** Follow the answer while it streams — but only from the live edge.
   *  See `use-live-edge`: the thread used to scroll exactly once, in the turn's
   *  `finally`, so nothing followed a streaming answer and the reader was
   *  yanked to the bottom when it ended no matter where they were reading. */
  const liveEdge = useLiveEdge([turns, streaming]);

  /** Poll a durable agent turn. The conversation is re-read only at terminal
   * state, so the persisted answer is the source of truth and no partial local
   * transcript can diverge from a later reload. */
  const pollJob = useCallback(
    async (jobId: string, cid: string, assistantId: string, title?: string) => {
      const generation = ++pollGenerationRef.current;
      const patch = (updates: Partial<Turn>) => {
        setTurns((prev) => prev.map((turn) =>
          turn.id === assistantId ? { ...turn, ...updates } : turn));
      };
      const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
      const updateProgress = (job: JobView) => {
        const progress = job.progress ?? {};
        const phase = String(progress.phase ?? "");
        const rawStage = String(progress.stage ?? "");
        const stage: Stage = rawStage === "reading" || rawStage === "thinking" ||
          rawStage === "working" || rawStage === "answering"
          ? rawStage
          : phase === "tool_call" || phase === "tool_result" || phase === "running"
            ? "working"
            : phase === "done" ? "answering" : "thinking";
        const detail = typeof progress.detail === "string" && progress.detail
          ? progress.detail
          : job.status === "queued" ? t("conv.jobQueued") : t("conv.jobRecovering");
        setLiveStage(stage);
        patch({ statusDetail: detail, stage, streaming: true });
      };

      setStreaming(true);
      while (generation === pollGenerationRef.current) {
        let job: JobView;
        try {
          job = await getJob(jobId);
        } catch (error) {
          if (error instanceof ApiError && [401, 403, 404].includes(error.status)) {
            patch({
              errorMessage: error.message,
              errorGuidance: t("conv.jobFailed"),
              streaming: false,
            });
            activeJobRef.current = null;
            abortRef.current = null;
            setStreaming(false);
            onTurnComplete?.({ title, conversationId: cid });
            return;
          }
          patch({ statusDetail: t("conv.jobRecovering"), stage: "thinking", streaming: true });
          await sleep(2000);
          continue;
        }
        if (generation !== pollGenerationRef.current) return;
        updateProgress(job);

        if (job.status === "done" || job.status === "failed" || job.status === "cancelled") {
          if (job.status === "done") {
            try {
              const conv = await getConversation(cid);
              setPlanMode(Boolean(conv.plan_mode?.active));
              setPlanStatus(conv.plan_status ?? "");
              setProjectId(conv.project_id ?? null);
              setTurns(replayTurns(conv));
            } catch (error) {
              if (!(error instanceof ApiError) || ![401, 403, 404].includes(error.status)) {
                // The worker has already persisted the answer. Keep the job
                // active locally and retry the read instead of replacing a
                // valid long-running result with a transient network error.
                patch({ statusDetail: t("conv.jobRecovering"), stage: "answering", streaming: true });
                await sleep(1500);
                continue;
              }
              patch({
                errorMessage: error instanceof Error ? error.message : t("conv.jobFailed"),
                errorGuidance: t("conv.jobRecovering"),
                streaming: false,
              });
            }
          } else if (job.status === "cancelled") {
            patch({ aborted: true, statusDetail: t("conv.jobCancelled"), streaming: false });
          } else {
            patch({
              errorMessage: job.exit_detail || t("conv.jobFailed"),
              errorGuidance: t("conv.jobRecovering"),
              streaming: false,
            });
          }
          activeJobRef.current = null;
          abortRef.current = null;
          setStreaming(false);
          setKnowledgeRevision((value) => value + 1);
          onTurnComplete?.({ title, conversationId: cid });
          return;
        }
        await sleep(1500);
      }
    },
    [onTurnComplete, t],
  );

  // ── Reload restore ──────────────────────────────────────────────────────────
  // Each message now carries its turn record too (ai-svc/app/conversations.py,
  // test 7 — conversation 787d964f7cff): `tool_calls` is the {name, args} log,
  // `usage` is the turn's "done" event usage dict ({} if none) and `ledger` its
  // ledger list ([] if none), so a replayed assistant turn rebuilds its
  // tool-activity cards, evidence table, lane summary, disclaimer and
  // "Continue" state the same way the live handlers below do — see
  // toolCallsFromPersisted / laneCountsFromLedger / FILE_DISCLAIMER above for
  // the pieces that are reconstructed rather than read back verbatim (a
  // replayed call's outcome, the lane counts, and — usually — the disclaimer
  // string), because the backend does not persist any of those three as such.
  // The conversation id is adopted synchronously so a turn sent before the
  // replay fetch resolves still lands in the same thread; /ask falls back to a
  // fresh conversation when the id no longer exists.
  useEffect(() => {
    if (!initialConversationId) return;
    setConversationId(initialConversationId);
    let cancelled = false;
    // Resolve the conversation first. Besides making stale ids fail fast, this
    // keeps recovery compatible with embedded clients that do not yet expose
    // the optional jobs endpoint.
    getConversation(initialConversationId)
      .then(async (conv) => {
        // Include terminal jobs too: if the browser was closed just after a
        // worker failed or was cancelled, the last user message must not return
        // as an orphan with no explanation. A completed job is harmless because
        // its persisted assistant message makes the last row an assistant.
        const jobList = typeof listJobs === "function"
          ? await listJobs({
              conversationId: initialConversationId,
              status: ["queued", "running", "failed", "cancelled", "done"],
            })
          : { jobs: [] };
        return [conv, jobList] as const;
      })
      .then(([conv, jobList]) => {
        if (cancelled) return;
        // The switch's two facts, before the messages: its state, and whether
        // this thread can write to a workbook at all. `project_id` and not just
        // `fileId`, because selecting a thread from the project sidebar sets the
        // conversation id and nothing else — the server still grounds the turn on
        // the project's files and still offers all three gated tools.
        setPlanMode(Boolean(conv.plan_mode?.active));
        setPlanStatus(conv.plan_status ?? "");
        setProjectId(conv.project_id ?? null);
        const replayed = replayTurns(conv);
        const lastMessage = conv.messages[conv.messages.length - 1];
        const activeJob = jobList.jobs.find(
          (job) => job.name === "agent_turn" &&
            (job.status === "queued" || job.status === "running" ||
              (lastMessage?.role === "user" &&
                (job.status === "failed" || job.status === "cancelled"))),
        );
        let assistantId: string | undefined;
        if (activeJob && lastMessage?.role === "user") {
          const pending = newTurn("assistant");
          pending.retryMessage = lastMessage.content;
          pending.startedAt = activeJob.started_at ? activeJob.started_at * 1000 : Date.now();
          pending.statusDetail = t("conv.jobRecovering");
          pending.stage = "thinking";
          replayed.push(pending);
          assistantId = pending.id;
        }
        setTurns((prev) => (prev.length > 0 ? prev : replayed));
        if (activeJob && assistantId) {
          activeJobRef.current = {
            jobId: activeJob.id,
            conversationId: initialConversationId,
            assistantId,
            title: conv.title,
          };
          setStreaming(true);
          void pollJob(activeJob.id, initialConversationId, assistantId, conv.title);
        }
      })
      .catch(() => {
        if (cancelled) return;
        // Conversation no longer exists server-side — drop it from the URL.
        onConversationId?.(null);
        // AND RESOLVE THE SWITCH. `planMode` starts at `null` meaning "the
        // thread's stored value has not come back yet", and `null` renders the
        // plan switch DISABLED. On this path it never comes back — so the
        // switch stayed greyed out for the rest of the session, on a thread
        // that is now a fresh one. `false` is what a fresh thread starts at,
        // and this IS one: the id has just been dropped.
        setPlanMode(false);
        setPlanStatus("");
      });
    return () => {
      cancelled = true;
    };
  }, [initialConversationId, onConversationId, pollJob, t]);

  // Start a durable turn and recover its persisted result by polling.
  const send = useCallback(
    async (message: string, effortOverride?: ReasoningEffort) => {
      if (!message.trim() || streaming) return;
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      setLiveStage(undefined);
      setStreaming(true);
      const userTurn = newTurn("user", message);
      const asstTurn = newTurn("assistant");
      asstTurn.retryMessage = message;
      setTurns((prev) => [...prev, userTurn, asstTurn]);
      setPlanStatus("");
      let resolvedConversationId = conversationId;
      const patchTurn = (updates: Partial<Turn>) => {
        setTurns((prev) => prev.map((turn) =>
          turn.id === asstTurn.id ? { ...turn, ...updates } : turn));
      };
      try {
        // Compatibility for older isolated clients/tests that still expose only
        // the streaming API. Production builds expose startAgentJob and always
        // take the durable path below; keeping this adapter makes the migration
        // non-breaking for embedded consumers during a rolling deploy.
        if (typeof startAgentJob !== "function") {
          let reasoning = "";
          let text = "";
          let toolCalls: ToolCallEvent[] = [];
          let toolResults: ToolResultEvent[] = [];
          let ledger = new Map<string, EvidenceRef>();
          try {
            const cid = await ask({
              message,
              fileId,
              conversationId,
              reasoningEffort: effortOverride ?? reasoningEffort,
              webMode,
              planMode,
              signal: controller.signal,
              onConversationId: (freshCid) => {
                setConversationId(freshCid);
                onConversationId?.(freshCid);
              },
              onEvent: (event: StreamEvent) => {
                switch (event.type) {
                  case "status": {
                    const status = event as StatusEvent;
                    setLiveStage(status.stage);
                    patchTurn({ statusDetail: status.detail, stage: status.stage });
                    break;
                  }
                  case "reasoning":
                    reasoning += (event as ReasoningEvent).text;
                    patchTurn({ reasoning });
                    break;
                  case "text":
                    text += event.text;
                    patchTurn({ text });
                    break;
                  case "tool_call":
                    toolCalls = [...toolCalls, event as ToolCallEvent];
                    patchTurn({ toolCalls });
                    break;
                  case "tool_result":
                    toolResults = [...toolResults, event as ToolResultEvent];
                    patchTurn({ toolResults });
                    break;
                  case "evidence":
                    ledger = new Map(ledger);
                    for (const ref of (event as EvidenceEvent).refs) ledger.set(ref.ref_id, ref);
                    patchTurn({ ledger });
                    break;
                  case "error":
                    ledger = new Map();
                    patchTurn({
                      errorMessage: event.message,
                      errorGuidance: (event as { guidance?: string }).guidance,
                      ledger,
                      streaming: false,
                    });
                    break;
                  case "done": {
                    const done = event as DoneEvent;
                    ledger = new Map(done.ledger.map((ref) => [ref.ref_id, ref]));
                    const usage = done.usage as Record<string, unknown>;
                    patchTurn({
                      streaming: false,
                      ledger,
                      publication: done.publication,
                      lanes: done.lanes,
                      disclaimer: done.disclaimer || undefined,
                      turnCut:
                        (usage?.turn_cut === true && usage?.answer_source !== "model") ||
                        Number(usage?.pending_calls ?? 0) > 0 ||
                        Number(usage?.background_tasks ?? 0) > 0,
                      usage: usageOrUndefined(usage),
                      serverTurnId: serverTurnIdFrom(done),
                      review: done.review,
                    });
                    if (done.review === "plan") setPlanStatus("presented");
                    break;
                  }
                }
              },
            });
            resolvedConversationId = cid;
            if (cid) {
              setConversationId(cid);
              onConversationId?.(cid);
            }
          } catch (error) {
            if ((error as Error).name === "AbortError") {
              patchTurn({ aborted: true, streaming: false, ledger: new Map() });
            } else {
              patchTurn({
                errorMessage: error instanceof Error ? error.message : t("conv.streamFailed"),
                streaming: false,
                ledger: new Map(),
              });
            }
          } finally {
            setStreaming(false);
            setKnowledgeRevision((value) => value + 1);
            patchTurn({ streaming: false });
            onTurnComplete?.({ title: message, conversationId: resolvedConversationId });
          }
          return;
        }
        const started = await startAgentJob({
          message,
          fileId,
          conversationId,
          reasoningEffort: effortOverride ?? reasoningEffort,
          webMode,
          planMode,
        });
        resolvedConversationId = started.conversation_id;
        setConversationId(started.conversation_id);
        onConversationId?.(started.conversation_id);
        activeJobRef.current = {
          jobId: started.job.id,
          conversationId: started.conversation_id,
          assistantId: asstTurn.id,
          title: message,
        };
        if (controller.signal.aborted) {
          await requestJobCancel(started.job.id).catch(() => undefined);
        }
        await pollJob(started.job.id, started.conversation_id, asstTurn.id, message);
      } catch (error) {
        patchTurn({
          errorMessage: error instanceof Error ? error.message : t("conv.streamFailed"),
          errorGuidance: t("conv.jobRecovering"),
          streaming: false,
        });
        setStreaming(false);
        activeJobRef.current = null;
        abortRef.current = null;
        onTurnComplete?.({ title: message, conversationId: resolvedConversationId });
      }
    },
    [fileId, conversationId, streaming, reasoningEffort, webMode, planMode,
     onConversationId, onTurnComplete, pollJob, t],
  );

  // Auto-send a suggested question (from Briefing or the no-file welcome screen).
  /** Retry only after checking the durable conversation and job register. */
  const retryAfterError = useCallback(
    async (message: string) => {
      if (streaming) return;
      const cid = conversationId;
      if (cid) {
        try {
          const conv = await getConversation(cid);
          const last = conv.messages[conv.messages.length - 1];
          if (last?.role === "assistant") {
            // The WHOLE thread, not the one message: the local turns include a
            // failed assistant turn that the server never had, and splicing one
            // row into that would leave the error card above the answer.
            setTurns(replayTurns(conv));
            return;
          }
        } catch {
          // A transient read failure must not by itself duplicate a turn. The
          // job register below is the second recovery source.
        }
        if (typeof listJobs === "function") {
          try {
            const jobs = await listJobs({
              conversationId: cid,
              status: ["queued", "running"],
            });
            const active = jobs.jobs.find((job) =>
              job.name === "agent_turn" &&
              (job.status === "queued" || job.status === "running"));
            if (active) {
              const localAssistant = [...turnsRef.current].reverse().find((turn) =>
                turn.role === "assistant" && turn.retryMessage === message);
              const pending = localAssistant ? { ...localAssistant } : newTurn("assistant");
              pending.retryMessage = message;
              pending.startedAt = active.started_at ? active.started_at * 1000 : Date.now();
              pending.statusDetail = t("conv.jobRecovering");
              pending.stage = "thinking";
              setTurns((prev) => localAssistant
                ? prev.map((turn) => turn.id === pending.id ? pending : turn)
                : [...prev, pending]);
              activeJobRef.current = {
                jobId: active.id,
                conversationId: cid,
                assistantId: pending.id,
                title: message,
              };
              setStreaming(true);
              await pollJob(active.id, cid, pending.id, message);
              return;
            }
          } catch {
            // Status lookup is best-effort. The explicit retry remains useful
            // after a terminal failure or when an older backend has no jobs API.
          }
        }
      }
      void send(message);
    },
    [conversationId, streaming, send, pollJob, t],
  );

  // Guarded by id, not text, so: (a) the same question can be asked twice in a
  // row and still fires each time, and (b) React's dev-mode double effect-invoke
  // never sends it twice. Input is never pre-filled — it goes straight out as a
  // user turn, exactly like typing it and pressing Enter would.
  const sentQuestionIdRef = useRef<number | undefined>(undefined);
  useEffect(() => {
    if (initialQuestion && sentQuestionIdRef.current !== initialQuestion.id) {
      sentQuestionIdRef.current = initialQuestion.id;
      send(initialQuestion.text);
    }
  }, [initialQuestion]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    // Full width, with the READING COLUMN inside. It used to be the other way
    // round: `maxWidth: 860px` on this element and no `margin: auto`, so on any
    // viewport wider than 860px the entire conversation — turns and composer
    // alike — sat flush against the left edge with the rest of the surface
    // empty. Constraining the measure is right; constraining the container is
    // what pinned it to one side.
    <div className="flex h-full flex-col">
      {/* Turn list */}
      <div
        ref={liveEdge.ref}
        className="relative flex-1 overflow-y-auto"
        role="log"
        aria-live="polite"
        // Was the hardcoded English string "Conversation". Through `t()` it is
        // the same word for the Playwright suite (which runs en-US) and the
        // right word for the Spanish default that every other reader gets.
        aria-label={t("nav.conversation")}
      >
        <div className="mx-auto w-full max-w-(--lane-max) px-4 py-6 @min-[40rem]/platform-lane:px-6">
        {turns.length === 0 && (
          <>
            <EmptyState
              className={uploader && !fileId ? "py-10" : "py-16"}
              icon={<MessageSquare aria-hidden />}
              title={fileId ? t("conv.emptyFile") : t("conv.emptyNoFile")}
              description={t("conv.traceClaim")}
            />
            {uploader && !fileId && <div className="mx-auto max-w-(--measure)">{uploader}</div>}
          </>
        )}

        {turns.map((turn) =>
          turn.role === "user" ? (
            <UserBubble key={turn.id} message={turn.message!} />
          ) : (
            <AssistantBubble
              key={turn.id}
              turn={turn}
              onCoordinateClick={onCoordinateClick}
              onOpenInRail={onOpenInRail}
              onRetry={send}
              onRetryAfterError={retryAfterError}
              isLast={turn === turns[turns.length - 1]}
              // The thread this turn belongs to, for the trajectory toggle's
              // `GET /conversations/{cid}/trace`. Undefined only for the very
              // first turn of a brand-new thread, whose id arrives when `ask`
              // resolves — the toggle appears on the next render, and shows
              // nothing wrong in the meantime.
              conversationId={conversationId}
              // The composer's current level, so the turn's "Deeper" action
              // knows which rung is next and disappears at the top.
              reasoningEffort={reasoningEffort}
            />
          ),
        )}
        <KnowledgeSavePanel conversationId={conversationId} revision={knowledgeRevision} />
        </div>
      </div>

      {/* The way back, and the reason scrolling away is safe. Without it,
          leaving the live edge during a long turn is a one-way door. */}
      {!liveEdge.atEdge && (
        <div className="pointer-events-none relative">
          <Button
            size="sm"
            variant="secondary"
            onClick={liveEdge.jumpToEdge}
            className="pointer-events-auto absolute -top-12 left-1/2 -translate-x-1/2 shadow-(--shadow-md)"
          >
            <ArrowDown aria-hidden />
            {t("conv.jumpToLatest")}
          </Button>
        </div>
      )}

      {/* Input */}
      <Composer
        fileId={fileId}
        input={input}
        setInput={setInput}
        streaming={streaming}
        reasoningEffort={reasoningEffort}
        planMode={planMode}
        setPlanMode={setPlanMode}
        planVisible={planVisible}
        planStatus={planStatus}
        webMode={webMode}
        setWebMode={setWebMode}
        setReasoningEffort={setReasoningEffort}
        onSend={send}
        onStop={stopTurn}
      />
    </div>
  );
}
