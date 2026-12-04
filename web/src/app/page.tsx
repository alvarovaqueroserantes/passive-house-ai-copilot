/**
 * Passive House Copilot — main page.
 *
 * Shell layout:
 *   Left sidebar  : file upload + navigation between surfaces
 *   Main panel    : active surface (Briefing | Conversation | Cell Inspector | Graph)
 *   Right drawer  : Cell Inspector overlay (opens on coordinate click from any surface)
 *
 * The four surfaces are NOT independent tabs — they share state (file_id, conversation_id,
 * the active cell coordinate). Navigation is a single page, not routing.
 */
"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Check,
  ClipboardList,
  Contrast,
  Languages,
  MessageSquare,
  Moon,
  PanelLeft,
  Plus,
  Search,
  Share2,
  Sun,
  X,
} from "lucide-react";
import type {
  CellData,
  ConversationSummary,
  PhppProject,
  UploadResult,
} from "@/lib/types";
import { getFilePreview, getGraphStatus } from "@/lib/api";
import { sleepVisible } from "@/lib/poll";
import { I18nProvider, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import {
  Card,
  IconButton,
  Segmented,
  TooltipProvider,
} from "@/components/ui";
import {
  CommandPalette,
  useCommandShortcut,
  type PaletteThread,
} from "@/components/CommandPalette";
import { FileUpload } from "@/components/FileUpload";
import {
  DropOverlay,
  useWindowFileDrop,
  useWindowFilePaste,
} from "@/components/DropOverlay";
import { WorkbookStatus } from "@/components/WorkbookStatus";
import { LiveTurnChip, type LiveTurnState } from "@/components/LiveTurn";
import { useIngest } from "@/lib/use-ingest";
import { Briefing } from "@/components/Briefing";
import { ProjectSidebar, type ActiveFileRef } from "@/components/ProjectSidebar";
import {
  ConversationHost,
  type ConversationSessionSnapshot,
} from "@/components/ConversationHost";
import type { PendingQuestion } from "@/components/Conversation";
import { Rail, railLabel, type RailItem } from "@/components/Rail";
import { RailStrip, type RailSlot } from "@/components/RailStrip";
import { WorkbookSheets, previewForFile } from "@/components/WorkbookSheets";
import {
  RailSeparator,
  clampRail,
  readStoredRailWidth,
  storeRailWidth,
} from "@/components/RailSeparator";
import { GraphView } from "@/components/GraphView";
import { formatCount } from "@/lib/format";
import { useRailFocus } from "@/lib/use-rail-focus";

type Surface = "briefing" | "conversation" | "graph";

/** The rail panel's id, so the separator can name what it sizes
 *  (`aria-controls`). One constant, because the two must agree. */
const RAIL_PANEL_ID = "platform-rail-panel";

interface FileState {
  fileId: string;
  fileName: string;
}

// Proven-good example questions for knowledge-only mode (no workbook attached) —
// every one of these has been live-verified to return a real, cited answer.
// The KEYS, not the questions: these are text the reader SENDS, and a Spanish
// reader clicking one was asking the model a question in a language they had
// told the product not to use.
const EXAMPLE_QUESTION_KEYS = [
  "ask.example1",
  "ask.example2",
  "ask.example3",
  "ask.example4",
];

/**
 * The shell, and every label in it.
 *
 * This is a separate component from the default export ON PURPOSE. `Shell`
 * calls `useI18n()`, and a hook only sees a provider that is ABOVE it in the
 * tree — not one the same component returns. Previously `Page` did both: it
 * read `t` at the top of its body and mounted `<I18nProvider>` inside its own
 * JSX, so `t` resolved against the default context, whose implementation is
 * `t: (key) => key`. Every label computed in the body rendered as its own key.
 *
 * Measured live before the fix: the three navigation buttons read
 * "nav.briefing", "nav.conversation" and "nav.graph" on screen, in both
 * locales, while the keys themselves were present and correct in both
 * dictionaries. Splitting the component is the whole fix; nothing about the
 * dictionaries changed.
 */
function Shell() {
  const { t, locale, setLocale } = useI18n();
  const { theme, cycle: cycleTheme, label: themeLabel } = useTheme();
  const [file, setFile] = useState<FileState | null>(null);
  // Conversation is the home surface: attaching a workbook and asking is the
  // product, and it is the only surface that works with no file at all. Briefing
  // and Graph view remain one click away — they are reference, not the front door.
  const [surface, setSurface] = useState<Surface>("conversation");
  // Bumped whenever a turn finishes, so the thread list re-sorts and picks up a
  // title the first question generated.
  const [threadsKey, setThreadsKey] = useState(0);
  const [pendingQuestion, setPendingQuestion] = useState<PendingQuestion | undefined>();
  /** Stable local keys let a streamed thread move from the visible slot to a
   * hidden background slot without remounting its Conversation component. */
  const [conversationSessionKey, setConversationSessionKey] = useState("draft-0");
  const conversationSessionKeyRef = useRef("draft-0");
  const nextDraftKeyRef = useRef(1);
  const sessionKeyByConversationRef = useRef(new Map<string, string>());
  const [backgroundNotifications, setBackgroundNotifications] = useState<ConversationSessionSnapshot[]>([]);
  const liveSessionsRef = useRef(new Map<string, LiveTurnState>());
  const [backgroundRunningKeys, setBackgroundRunningKeys] = useState<string[]>([]);
  /** What the right rail HOLDS, and which of it is showing.
   *
   *  Two slots, not one, and they PERSIST across a close. `setRail(null)` used
   *  to be the only close path, so closing the panel destroyed what was in it:
   *  a reader who opened a KPI breakdown, closed it to see the answer
   *  underneath, and wanted it back had to find the tool card again — assuming
   *  the turn was still on screen. An artefact you re-open by re-finding its
   *  source is an artefact you did not keep.
   *
   *  `Rail.tsx`'s own docstring — "One item at a time, replaced by the next" —
   *  stays true of what is DISPLAYED. It was never a reason to forget the other
   *  one. */
  const [railCell, setRailCell] = useState<Extract<RailItem, { kind: "cell" }> | null>(null);
  const [railTool, setRailTool] = useState<Extract<RailItem, { kind: "tool" }> | null>(null);
  const [railSlot, setRailSlot] = useState<RailSlot | null>(null);
  /** The reader's own rail width, or `null` to let the CSS `clamp` decide.
   *
   *  `null` on the server and on the first paint: `localStorage` is a
   *  ReferenceError during SSR, and reading it in a `useState` initialiser is
   *  how this app 500'd once before. The stored value is adopted in an effect,
   *  and until it arrives the CSS clamp is the answer — which is why there is
   *  no layout flash to guard against. */
  const [railWidth, setRailWidth] = useState<number | null>(null);
  const mainRef = useRef<HTMLElement | null>(null);
  /** What the lane and the rail actually share, MEASURED.
   *
   *  Not read from a ref during render — that is `null` on the first pass and
   *  never updates when the window changes, so the separator would report a
   *  percentage computed from a stale or absent number. An observer is what
   *  makes `aria-valuenow` true rather than plausible. */
  const [mainWidth, setMainWidth] = useState(0);

  useEffect(() => {
    const stored = readStoredRailWidth();
    if (stored !== null) setRailWidth(stored);
  }, []);

  useEffect(() => {
    const el = mainRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([entry]) => {
      setMainWidth(Math.round(entry.contentRect.width));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const onRailResize = useCallback((px: number) => {
    setRailWidth(px);
    storeRailWidth(px);
  }, []);
  const [graphCellData, setGraphCellData] = useState<CellData | null>(null);
  const [conversationId, setConversationId] = useState<string | undefined>();
  // The project (ai-svc/app/phpp_projects.py) the current file belongs to —
  // set from the upload response or the ?project= URL param, never guessed.
  // Undefined is a valid state: a knowledge-only conversation has no project.
  const [activeProjectId, setActiveProjectId] = useState<string | undefined>();
  // "Ya tenías un proyecto…" — shown once, briefly, when an upload JOINS an
  // existing project instead of creating one, per Alvaro's 2026-08-24 note
  // that a silent join looks like a bug.
  const [projectNotice, setProjectNotice] = useState<string | null>(null);
  // Post-upload warnings the upload payload carries but the UI used to drop
  // (macros / PII redactions) — a silent .xlsm looks like a broken upload
  // (audit finding A12), so the file must SAY what the backend found.
  const [uploadNotice, setUploadNotice] = useState<string | null>(null);
  /** The server's own read of the ATTACHED workbook — kept so the sheet names
   *  can be shown; see `WorkbookSheets` for why the server has been sending
   *  this since the upload route was written and nothing rendered it.
   *
   *  IT CARRIES THE FILE ID IT DESCRIBES, and that is the whole point. This
   *  used to be the bare preview, written only by `onUploaded` — a function of
   *  the last UPLOAD rather than of the attached file. There are six `setFile`
   *  call sites and only one of them is an upload: opening another project from
   *  the sidebar left workbook A's sheet names and A's "{n} sheets read" sitting
   *  under workbook B's filename, under help text inviting the reader to name
   *  one of those tabs in a question. A false statement about somebody's file,
   *  on the primary navigation path, in a product whose first rule is that it
   *  does not make them. Keying it means a mismatch renders nothing instead. */
  const [preview, setPreview] = useState<{ fileId: string; data: unknown } | null>(null);
  /** Mirrors `preview.fileId` for the effect below to read without depending on it. */
  const previewFor = useRef<string | null>(null);
  // Sidebar-open state only matters below the responsive breakpoint (see
  // .platform-sidebar in globals.css) — at desktop widths the CSS never reads it.
  const [sidebarOpen, setSidebarOpen] = useState(false);
  /** Graph-compile readiness for the sidebar chip: null = checking/compiling,
   *  true = ready, false = status unavailable (poll ceiling hit). */
  const [fileReady, setFileReady] = useState<boolean | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  /** The turn in flight, reported by `Conversation` (P6).
   *
   *  A turn runs for tens of seconds and its only sign of life used to be
   *  inside the conversation surface: switching to the briefing to check a
   *  number while you waited made the platform look idle, and put the Stop
   *  button on a surface you were no longer on. */
  const [liveTurn, setLiveTurn] = useState<LiveTurnState | null>(null);
  /** The job register says this compile has not STARTED: the workbook lane is one
   *  worker and somebody else's book is in it. Without this the chip says
   *  "compiling" for work that is not happening, and the elapsed counter beside
   *  it reads as this reader's own compile being slow. `Briefing` has told the
   *  truth about this since Wave 4; the top bar was still guessing. */
  const [fileQueued, setFileQueued] = useState(false);
  /** Which step the compile is on, straight from `phpp_brain`. `null` when it
   *  is not running one — never a guess, and never a percentage. */
  const [fileStage, setFileStage] = useState<string | null>(null);
  const questionIdRef = useRef(0);

  const activateSessionKey = useCallback((key: string) => {
    conversationSessionKeyRef.current = key;
    setConversationSessionKey(key);
  }, []);

  const startDraftSession = useCallback(() => {
    const key = `draft-${nextDraftKeyRef.current++}`;
    activateSessionKey(key);
    return key;
  }, [activateSessionKey]);

  /** Patch the URL's query params without dropping the others — the file and
   *  conversation ids must survive each other's updates so reloads restore both. */
  const updateUrl = useCallback((patch: (p: URLSearchParams) => void) => {
    const params = new URLSearchParams(window.location.search);
    patch(params);
    const qs = params.toString();
    window.history.replaceState(null, "", qs ? `?${qs}` : window.location.pathname);
  }, []);

  // Compiling a workbook's graph costs the user the better part of a minute, so the
  // file it produced lives in the URL: a reload, or a link sent to a colleague,
  // reopens that analysis instead of starting it again. Same for the conversation.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const fileId = params.get("file");
    if (fileId) setFile({ fileId, fileName: params.get("name") || fileId });
    const cid = params.get("conversation");
    if (cid) {
      sessionKeyByConversationRef.current.set(cid, cid);
      activateSessionKey(cid);
      setConversationId(cid);
    }
    const pid = params.get("project");
    if (pid) setActiveProjectId(pid);
  }, [activateSessionKey]);

  // The join notice is a brief, dismissable aside, not a persistent banner —
  // clear it on its own after a few seconds so it never outlives its news.
  useEffect(() => {
    if (!projectNotice) return;
    const t = setTimeout(() => setProjectNotice(null), 6000);
    return () => clearTimeout(t);
  }, [projectNotice]);

  useEffect(() => {
    if (!uploadNotice) return;
    const t = setTimeout(() => setUploadNotice(null), 10000);
    return () => clearTimeout(t);
  }, [uploadNotice]);

  // Sidebar readiness gate: the ✓ must mean the graph actually compiled, not
  // just "upload finished". Reuses the same GET /files/graph-status endpoint
  // Briefing already polls — never a new signal. Ceiling of 200 polls × 3 s
  // mirrors Briefing's own cap; on give-up the chip shows "status unavailable"
  // rather than an endless amber lie.
  useEffect(() => {
    if (!file) {
      setFileReady(null);
      setFileQueued(false);
      return;
    }
    let cancelled = false;
    // The same wall-clock deadline `Briefing.tsx` uses, and for the same reason:
    // the wait pauses while the tab is hidden, so a COUNT of polls stops being a
    // measure of how long the reader has been waiting.
    const deadline = Date.now() + 600_000;
    const abort = new AbortController();
    setFileReady(null);
    setFileError(null);
    setFileQueued(false);
    setFileStage(null);
    const poll = async () => {
      try {
        const s = await getGraphStatus(file.fileId);
        if (cancelled) return;
        if (s.ready) {
          setFileReady(true);
          return;
        }
        if (s.error) {
          setFileError(s.error ?? null);
          setFileReady(false);
          return;
        }
        setFileQueued(s.compile?.status === "queued");
        setFileStage(s.stage ?? null);
      } catch {
        // 404 (file gone) or transient — keep polling; Briefing owns the
        // not-found recovery and will clear `file` itself.
      }
      if (cancelled) return;
      // A compile is measured at 88 s and can exceed 120 s on a shared VPS, so
      // the ceiling is 10 min — long enough for any valid workbook, but never an
      // endless lie.
      if (Date.now() >= deadline) {
        setFileReady(false);
        return;
      }
      // Not `setTimeout`: this loop and `Briefing.tsx`'s poll the SAME endpoint
      // for the same file at the same cadence, and neither used to stop when the
      // tab went to the background — 40 requests a minute for a chip nobody was
      // looking at. `sleepVisible` parks while the page is hidden and fires at
      // once when it comes back.
      void sleepVisible(3000, abort.signal).then(poll, () => {});
    };
    poll();
    return () => {
      cancelled = true;
      abort.abort();
    };
  }, [file?.fileId]); // eslint-disable-line react-hooks/exhaustive-deps

  /** Keep the sheet receipt describing the workbook that is actually attached.
   *
   *  One effect rather than a line in each of the six `setFile` call sites: the
   *  two sidebar handlers are the ones that were reported, but `?file=` on
   *  reload never had a preview at all, and the two that set `file` to null left
   *  the old one loaded and ready to reappear under the next workbook opened.
   *  Keyed on the id, this cannot miss a transition that has not been written
   *  yet. `onUploaded` seeds the state first, so the common path never fetches.
   *
   *  A failure leaves it null — the panel then renders nothing, which is the
   *  honest answer for "we could not read this file's sheets". */
  useEffect(() => {
    const fileId = file?.fileId;
    if (!fileId) {
      previewFor.current = null;
      setPreview(null);
      return;
    }
    // The ref, not the state, because reading the state here would put it in the
    // dependency array and the effect would re-run on its own write.
    if (previewFor.current === fileId) return; // `onUploaded` already seeded it
    let cancelled = false;
    previewFor.current = null;
    setPreview(null); // clear FIRST: a stale receipt must not survive a frame
    getFilePreview(fileId)
      .then((data) => {
        if (cancelled) return;
        previewFor.current = fileId;
        setPreview({ fileId, data });
      })
      .catch(() => {
        /* leaves it null — the panel renders nothing, which is the honest answer */
      });
    return () => {
      cancelled = true;
    };
  }, [file?.fileId]);

  // Called when user uploads a file. The upload response now also resolves
  // the workbook's project (ai-svc/app/phpp_projects.py resolve()) — reusing
  // a workbook already attached before joins the SAME project rather than
  // spawning a duplicate, and `project_created === false` is the signal to
  // say so plainly instead of joining silently.
  const onUploaded = useCallback((result: UploadResult) => {
    startDraftSession();
    setPendingQuestion(undefined);
    setFile({ fileId: result.file_id, fileName: result.original_name });
    // Seeded, not fetched: the upload response already carries this file's own
    // preview, so the common path costs no extra request. The effect below
    // covers every OTHER way a workbook becomes the attached one.
    previewFor.current = result.file_id;
    setPreview({ fileId: result.file_id, data: result.preview ?? null });
    setActiveProjectId(result.project_id);
    updateUrl((p) => {
      p.set("file", result.file_id);
      p.set("name", result.original_name);
      if (result.project_id) p.set("project", result.project_id);
      else p.delete("project");
      // A new workbook grounds a new analysis; the previous thread's
      // conversation id is stale the moment the file changes.
      p.delete("conversation");
    });
    setConversationId(undefined);
    setSurface("briefing");
    setRailSlot(null);
    setGraphCellData(null);
    // The sidebar owns its own project/thread fetch — bump it so the new or
    // joined project shows up immediately instead of on the next turn.
    setThreadsKey((n) => n + 1);
    setProjectNotice(
      result.project_id && result.project_created === false
        ? t("sidebar.joinedProject", { name: result.original_name })
        : null,
    );
    const notices: string[] = [];
    if (result.macros_warning) notices.push(result.macros_warning);
    if (result.pii_redactions && result.pii_redactions > 0) {
      notices.push(
        t(result.pii_redactions === 1 ? "upload.piiOne" : "upload.piiMany", {
          n: result.pii_redactions,
        }),
      );
    }
    setUploadNotice(notices.length > 0 ? notices.join(" · ") : null);
  }, [startDraftSession, updateUrl, t]);

  // ── Ingestion ───────────────────────────────────────────────────────────────
  // Owned here, not by the sidebar's FileUpload, so a 10 MB transfer survives
  // navigating, opening a thread, or closing the drawer it started in — and so
  // that the window-wide drop target and a paste into the composer reach the
  // same machine. The status it produces is rendered in the top bar, which
  // exists on every surface and on a phone.
  const ingest = useIngest(onUploaded);
  const draggingFile = useWindowFileDrop(ingest.accept);
  useWindowFilePaste(ingest.accept);

  // Called when a ?file= link points at a file the backend no longer has (404).
  // Drops the stale link and returns to the upload screen instead of leaving
  // the user staring at an error with no way forward. The conversation param
  // survives — knowledge-only chat is still valid without the file.
  const onFileNotFound = useCallback(() => {
    setFile(null);
    setActiveProjectId(undefined);
    updateUrl((p) => {
      p.delete("file");
      p.delete("name");
      p.delete("project");
    });
    setSurface("briefing");
    setRailSlot(null);
    setGraphCellData(null);
  }, [updateUrl]);

  // From the sidebar: start a fresh thread grounded on a project's primary
  // workbook without re-uploading it — the file id is already known from
  // GET /phpp-projects. Mirrors onUploaded's URL/state bookkeeping but skips
  // the upload round-trip and the join notice (there is nothing to join).
  const onOpenProjectFile = useCallback((f: ActiveFileRef, projectId: string) => {
    startDraftSession();
    setPendingQuestion(undefined);
    setFile(f);
    setActiveProjectId(projectId);
    updateUrl((p) => {
      p.set("file", f.fileId);
      p.set("name", f.fileName);
      p.set("project", projectId);
      p.delete("conversation");
    });
    setConversationId(undefined);
    setSurface("conversation");
    setRailSlot(null);
    setGraphCellData(null);
  }, [startDraftSession, updateUrl]);

  // From the sidebar: open a thread that ALREADY belongs to a project. This
  // must attach that project's primary workbook, not just replay the thread —
  // reproduced by the reviewer (2026-08-24): opening an existing project
  // thread left `file`/`activeProjectId` untouched, so Briefing and Graph
  // view (both gated on `file`) stayed dead until the user abandoned the
  // thread for "+ Nueva en este proyecto". Same URL/state bookkeeping as
  // onOpenProjectFile, plus the conversation id itself.
  const onSelectProjectThread = useCallback((cid: string, f: ActiveFileRef, projectId: string) => {
    const key = sessionKeyByConversationRef.current.get(cid) ?? `conversation-${cid}`;
    sessionKeyByConversationRef.current.set(cid, key);
    activateSessionKey(key);
    setBackgroundNotifications((current) => current.filter((item) => item.key !== key));
    setPendingQuestion(undefined);
    setFile(f);
    setActiveProjectId(projectId);
    setConversationId(cid);
    updateUrl((p) => {
      p.set("file", f.fileId);
      p.set("name", f.fileName);
      p.set("project", projectId);
      p.set("conversation", cid);
    });
    setSurface("conversation");
    setRailSlot(null);
    setGraphCellData(null);
  }, [activateSessionKey, updateUrl]);

  // From the sidebar's loose ("no workbook") group: start a thread with NO
  // file attached, clearing whatever project/file context was active — the
  // loose group's whole point is knowledge-only mode, so its "+ Nueva
  // conversación" must not silently inherit the previous thread's workbook.
  const onNewLooseThread = useCallback(() => {
    startDraftSession();
    setPendingQuestion(undefined);
    setFile(null);
    setActiveProjectId(undefined);
    setConversationId(undefined);
    updateUrl((p) => {
      p.delete("file");
      p.delete("name");
      p.delete("project");
      p.delete("conversation");
    });
    setSurface("conversation");
    setRailSlot(null);
    setGraphCellData(null);
  }, [startDraftSession, updateUrl]);

  // The conversation id lives in the URL alongside ?file=/?name= so a reload
  // restores the active thread. A background thread updates its own snapshot
  // but must never rewrite the URL underneath the reader's current thread.
  const onSessionConversationId = useCallback((key: string, cid: string | null) => {
    if (cid) sessionKeyByConversationRef.current.set(cid, key);
    if (key !== conversationSessionKeyRef.current) return;
    setConversationId(cid ?? undefined);
    updateUrl((p) => {
      if (cid) p.set("conversation", cid);
      else p.delete("conversation");
    });
  }, [updateUrl]);

  const onSessionTurnComplete = useCallback((snapshot: ConversationSessionSnapshot) => {
    liveSessionsRef.current.delete(snapshot.key);
    setBackgroundRunningKeys(
      [...liveSessionsRef.current.keys()].filter((key) => key !== conversationSessionKeyRef.current),
    );
    setThreadsKey((n) => n + 1);
    if (snapshot.key === conversationSessionKeyRef.current) return;
    setBackgroundNotifications((current) => [
      snapshot,
      ...current.filter((item) => item.key !== snapshot.key),
    ]);
  }, []);

  const onSessionLiveTurn = useCallback((snapshot: ConversationSessionSnapshot, live: LiveTurnState | null) => {
    if (live) liveSessionsRef.current.set(snapshot.key, live);
    else liveSessionsRef.current.delete(snapshot.key);
    const activeKey = conversationSessionKeyRef.current;
    setLiveTurn(snapshot.key === activeKey ? live : liveSessionsRef.current.get(activeKey) ?? null);
    setBackgroundRunningKeys(
      [...liveSessionsRef.current.keys()].filter((key) => key !== activeKey),
    );
  }, []);

  useEffect(() => {
    const activeKey = conversationSessionKeyRef.current;
    setLiveTurn(liveSessionsRef.current.get(activeKey) ?? null);
    setBackgroundRunningKeys(
      [...liveSessionsRef.current.keys()].filter((key) => key !== activeKey),
    );
  }, [conversationSessionKey]);

  const onOpenBackgroundNotification = useCallback((snapshot: ConversationSessionSnapshot) => {
    activateSessionKey(snapshot.key);
    setConversationId(snapshot.conversationId);
    setFile(snapshot.fileId ? { fileId: snapshot.fileId, fileName: snapshot.fileName ?? snapshot.fileId } : null);
    setActiveProjectId(snapshot.projectId);
    setPendingQuestion(undefined);
    setBackgroundNotifications((current) => current.filter((item) => item.key !== snapshot.key));
    updateUrl((p) => {
      if (snapshot.fileId) {
        p.set("file", snapshot.fileId);
        p.set("name", snapshot.fileName ?? snapshot.fileId);
      } else {
        p.delete("file");
        p.delete("name");
      }
      if (snapshot.projectId) p.set("project", snapshot.projectId);
      else p.delete("project");
      if (snapshot.conversationId) p.set("conversation", snapshot.conversationId);
      else p.delete("conversation");
    });
    setSurface("conversation");
    setRailSlot(null);
    setGraphCellData(null);
  }, [activateSessionKey, updateUrl]);

  // Called when user clicks a suggested question — from the Briefing surface's
  // failure-derived list, or the no-file welcome screen's example questions.
  // Every entry point funnels through here so they all behave identically.
  const onAskQuestion = useCallback((question: string) => {
    questionIdRef.current += 1;
    setPendingQuestion({ text: question, id: questionIdRef.current });
    setSurface("conversation");
  }, []);

  // Called when any number/coordinate is clicked to open the inspector
  const onCoordinateClick = useCallback((coordinate: string) => {
    setRailCell({ kind: "cell", coordinate });
    setRailSlot("cell");
  }, []);

  /** Open a tool's own result in the rail, by value. Never re-runs the tool:
   *  a second call could return something other than what the answer on screen
   *  was built from. */
  const onOpenInRail = useCallback((item: RailItem) => {
    if (item.kind === "tool") {
      setRailTool(item);
      setRailSlot("tool");
    } else {
      setRailCell(item);
      setRailSlot("cell");
    }
  }, []);

  /** The strip's toggle: clicking the slot already showing collapses the rail. */
  const onToggleRailSlot = useCallback(
    (slot: RailSlot) => setRailSlot((s) => (s === slot ? null : slot)),
    [],
  );

  // Focus return when the rail closes — WCAG 2.4.3. The hook owns the ref map
  // and the deferred focus; see `lib/use-rail-focus.ts` for why it is not six
  // lines here.
  const { registerSlot: registerRailSlot, closeRail } = useRailFocus(railSlot, setRailSlot);

  // Picking a thread from the sidebar. `undefined` means "a blank one": /ask
  // creates the row server-side on the first question, so there is nothing to
  // create here. The Conversation component is keyed on this id, so switching
  // threads remounts it and it replays the thread it was handed — without the
  // key it would keep the previous thread's turns on screen.
  const onSelectThread = useCallback((cid: string | undefined) => {
    const key = cid
      ? sessionKeyByConversationRef.current.get(cid) ?? `conversation-${cid}`
      : startDraftSession();
    if (cid) sessionKeyByConversationRef.current.set(cid, key);
    activateSessionKey(key);
    setBackgroundNotifications((current) => current.filter((item) => item.key !== key));
    setPendingQuestion(undefined);
    setConversationId(cid);
    updateUrl((p) => {
      if (cid) p.set("conversation", cid);
      else p.delete("conversation");
    });
    setSurface("conversation");
  }, [activateSessionKey, startDraftSession, updateUrl]);

  // Called from cell inspector when "Open graph view" is clicked
  const onOpenGraph = useCallback((cellData: CellData) => {
    setGraphCellData(cellData);
    setSurface("graph");
    setRailSlot(null);
  }, []);

  // Conversation works with or without a file — it is the whole point of
  // knowledge-only mode — so it alone is never gated on `file`.
  //
  // Order changed in F2: Conversation first, because it is the front door. The
  // old sidebar nav said so by giving that one row a bigger font and a heavier
  // weight than its two siblings, which is a hierarchy nobody can see and a
  // ragged list everybody can. Position carries it now.
  const navItems = [
    { value: "conversation" as const, label: t("nav.conversation"), icon: <MessageSquare aria-hidden /> },
    { value: "briefing" as const,     label: t("nav.briefing"),     icon: <ClipboardList aria-hidden />, disabled: !file },
    { value: "graph" as const,        label: t("nav.graph"),        icon: <Share2 aria-hidden />,        disabled: !file },
  ];

  // ── Command palette ───────────────────────────────────────────────────────
  const [paletteOpen, setPaletteOpen] = useState(false);
  const openPalette = useCallback(() => setPaletteOpen(true), []);
  useCommandShortcut(openPalette);

  // Handed up by ProjectSidebar, which is the single loader. See its
  // `onDataLoaded` prop for why the palette does not fetch its own copy.
  const [sidebarData, setSidebarData] = useState<{
    projects: PhppProject[];
    threads: ConversationSummary[];
  }>({ projects: [], threads: [] });
  const onSidebarData = useCallback(
    (data: { projects: PhppProject[]; threads: ConversationSummary[] }) =>
      setSidebarData(data),
    [],
  );

  const paletteThreads: PaletteThread[] = useMemo(() => {
    const projectName = new Map(sidebarData.projects.map((p) => [p.id, p.name]));
    return sidebarData.threads.map((th) => ({
      id: th.id,
      title: th.title?.trim() || t("sidebar.untitled"),
      context: th.project_id ? projectName.get(th.project_id) : undefined,
    }));
  }, [sidebarData, t]);

  const paletteActions = useMemo(
    () => [
      {
        id: "new-thread",
        label: t("sidebar.newConversation"),
        icon: <Plus aria-hidden />,
        onSelect: onNewLooseThread,
      },
      {
        id: "cycle-theme",
        label: t("cmd.cycleTheme"),
        icon: <Contrast aria-hidden />,
        onSelect: cycleTheme,
      },
      {
        id: "toggle-locale",
        label: locale === "es" ? "Switch to English" : "Cambiar a español",
        icon: <Languages aria-hidden />,
        onSelect: () => setLocale(locale === "es" ? "en" : "es"),
      },
    ],
    [t, onNewLooseThread, locale, setLocale],
  );

  /** The artefact currently on show, derived from the slot. */
  const rail: RailItem | null =
    railSlot === "cell" ? railCell : railSlot === "tool" ? railTool : null;

  // A cell rail has nothing to fetch without a workbook; a tool rail carries its
  // own payload and needs none. Gating both on `file` would make an artefact
  // from a knowledge-only turn unopenable.
  const railOpen = Boolean(rail && (rail.kind !== "cell" || file));

  const workbookStatus = (
    <WorkbookStatus
      ingest={ingest.state}
      file={file}
      fileReady={fileReady}
      fileError={fileError}
      queued={fileQueued}
      stage={fileStage}
      onDismissIngestError={ingest.dismiss}
    />
  );

  return (
    <TooltipProvider delayDuration={400}>
    <div className="platform-app">
      {/* ── Top bar ───────────────────────────────────────────────────────────
          Everything here used to live inside the sidebar, which below 900px is
          an off-canvas drawer — so on a phone the surface switcher, the
          workbook's compile state and the theme control did not exist until
          you opened a drawer. Surfaces are the app's primary navigation. */}
      <header className="platform-topbar">
        <button
          className={cn(
            "platform-sidebar-toggle shrink-0 items-center justify-center rounded-md",
            "size-11 border border-border bg-surface text-text-secondary",
            "hover:bg-surface-sunken focus-ring",
          )}
          onClick={() => setSidebarOpen(true)}
          aria-label={t("shell.openSidebar")}
        >
          <PanelLeft size={18} strokeWidth={1.5} aria-hidden />
        </button>

        {/* NOT `hidden md:block`, which is what it was.
            Measured 2026-09-04 at 390px: `display: none`. The comment above this
            block says the status moved here "so it is visible on a phone without
            opening this drawer", and it was hidden on exactly a phone — which
            also meant P3's upload percentage and compile timer, the whole point
            of putting a real progress display there, could not be seen on the
            device that most needs it. It now takes its own wrapped row below the
            breakpoint; see `.platform-topbar-status`. */}
        <div className="platform-topbar-status min-w-0 flex-1">{workbookStatus}</div>

        <div className="platform-topbar-nav">
          <Segmented
            options={navItems}
            value={surface}
            onValueChange={setSurface}
            label={t("shell.surfaces")}
          />
        </div>

        <div className="ml-auto flex shrink-0 items-center gap-1">
          {/* The turn in flight — on every surface, and on a phone. Placed in
              the always-visible cluster rather than in the workbook slot beside
              it, which is `hidden md:block`: a live turn is the one thing a
              small screen most needs to be able to see and stop. */}
          {liveTurn && (
            <LiveTurnChip
              live={liveTurn}
              // Absent when the reader is already looking at the turn: a button
              // that navigates to where you are is a control that does nothing.
              onGoToTurn={
                surface === "conversation" ? undefined : () => setSurface("conversation")
              }
            />
          )}

          <button
            onClick={openPalette}
            aria-label={t("cmd.open")}
            className={cn(
              "flex min-h-(--tap-target) items-center gap-2 rounded-md border border-border px-2.5",
              "text-xs text-text-muted hover:bg-surface-sunken hover:text-foreground",
              "focus-ring",
            )}
          >
            <Search size={15} strokeWidth={1.5} aria-hidden />
            <span className="hidden sm:inline">{t("cmd.shortcutHint")}</span>
            {/* A shortcut hint that is not a control: aria-hidden so the button
                is named by its label alone, not "Search Ctrl K". */}
            <kbd
              aria-hidden
              className="hidden rounded border border-border bg-surface-sunken px-1 font-sans text-2xs sm:inline"
            >
              Ctrl K
            </kbd>
          </button>

          <IconButton
            size="sm"
            aria-label={locale === "es" ? "Switch to English" : "Cambiar a español"}
            onClick={() => setLocale(locale === "es" ? "en" : "es")}
          >
            <span aria-hidden className="text-2xs font-semibold tracking-wide">
              {locale === "es" ? "ES" : "EN"}
            </span>
          </IconButton>

          <IconButton size="sm" aria-label={themeLabel} onClick={cycleTheme}>
            {theme === "dark" ? (
              <Moon size={17} strokeWidth={1.5} aria-hidden />
            ) : theme === "light" ? (
              <Sun size={17} strokeWidth={1.5} aria-hidden />
            ) : (
              <Contrast size={17} strokeWidth={1.5} aria-hidden />
            )}
          </IconButton>
        </div>
      </header>

    <div className="platform-shell">
      {/* Backdrop — narrow viewports only (see .platform-backdrop in globals.css);
          a no-op on desktop where the sidebar is never an overlay. */}
      <div
        className="platform-backdrop"
        onClick={() => setSidebarOpen(false)}
        aria-hidden={!sidebarOpen}
        hidden={!sidebarOpen}
      />

      {/* Sidebar */}
      <aside
        className={`platform-sidebar${sidebarOpen ? " platform-sidebar--open" : ""}`}
        aria-label={t("shell.sidebarNav")}
      >
        {/* Logo / product name */}
        <div className="shrink-0 border-b border-border px-4 pb-3 pt-4">
          <h1 className="m-0 text-base font-bold tracking-tight text-foreground">
            Passive House Copilot
          </h1>
          <p className="m-0 mt-0.5 text-xs text-text-muted">{t("brand.tagline")}</p>
        </div>

        {/* Workbook. The full drop target is ~240px of sidebar; once a workbook
            is attached it collapses to one row that can still replace it, which
            is the only thing it can still usefully do. */}
        <div className="shrink-0 p-3">
          {/* The sidebar keeps the workbook's row once there IS one. The empty
              state lives on the welcome surface instead — see `WelcomeScreen`'s
              `uploader` prop for the measurement. Exactly one of the two is
              mounted at a time, so there is exactly one `<input type="file">`. */}
          {file && (
            <>
              <FileUpload ingest={ingest} compact attachedName={file.fileName} />
              {/* Belt to the effect's braces: a preview may only ever describe
                  the workbook whose name is printed beside it. */}
              <WorkbookSheets preview={previewForFile(preview, file.fileId)} />
            </>
          )}
          {/* The status itself lives in the top bar (see `workbookStatus`), so
              it is visible on a phone without opening this drawer. */}

          {/* "Ya tenías un proyecto…" — brief and plain, per Alvaro's note
              that a silent join looks like a bug. Self-clears (see the
              projectNotice effect above); a close button lets it clear early. */}
          {projectNotice && (
            <Notice
              tone="accent"
              onDismiss={() => setProjectNotice(null)}
              dismissLabel={t("sidebar.dismiss")}
            >
              {projectNotice}
            </Notice>
          )}

          {uploadNotice && (
            <Notice
              tone="warn"
              onDismiss={() => setUploadNotice(null)}
              dismissLabel={t("sidebar.dismiss")}
            >
              {uploadNotice}
            </Notice>
          )}
        </div>

        {/* The surface switcher used to be three stacked buttons here. It is
            one Segmented control in the top bar now — see the header above. */}

        {/* Projects → their conversations, with loose (no-workbook) threads
            in their own group — the platform's own history, which used to be
            unreachable from the platform: the backend has always stored
            conversations, and nothing in the UI listed them, let alone
            grouped by workbook (Alvaro, 2026-08-23 / 2026-08-24). */}
        <ProjectSidebar
          activeConversationId={conversationId}
          activeProjectId={activeProjectId}
          onSelectThread={onSelectThread}
          onSelectProjectThread={onSelectProjectThread}
          onNewLooseThread={onNewLooseThread}
          onOpenProjectFile={onOpenProjectFile}
          refreshKey={threadsKey}
          onRequestClose={() => setSidebarOpen(false)}
          onDataLoaded={onSidebarData}
          backgroundNotifications={backgroundNotifications}
          backgroundRunning={backgroundRunningKeys.length}
          onOpenBackgroundNotification={onOpenBackgroundNotification}
        />

        {/* Status footer — never squeezed by the thread list above it. */}
        <StatusFooter />
      </aside>

      {/* Main content area */}
      <main
        ref={mainRef}
        className={cn(
          "platform-shell-main relative flex-1 overflow-hidden",
          railOpen && "platform-shell-main--rail-open",
        )}
        // The reader's width wins over the CSS clamp — but ONLY WHILE THE RAIL
        // IS OPEN. Applied unconditionally it overrode the `0px` default of a
        // closed rail, so once anyone dragged the divider the track stayed at
        // their width forever with nothing in it: measured on a 1707px window,
        // `720px 0px 640px 0px` — 640px of empty lane stolen from the answer,
        // which is the exact defect this whole round set out to remove.
        style={
          railOpen && railWidth !== null
            ? ({ "--rail-w": `${railWidth}px` } as React.CSSProperties)
            : undefined
        }
        aria-label={t("shell.mainContent")}
      >
        {/* Primary surface. Shifts right for the inspector drawer only at
            desktop widths (.platform-primary-surface--shifted, globals.css) — on
            a narrow viewport the drawer overlays full-width instead, so
            squeezing this column to a sliver never happens. */}
        <div className="platform-primary-surface overflow-auto">
          {/* Briefing / welcome — the file-gated home surface. Mounts/unmounts
              with `surface` as before; only Conversation needs to survive
              surface switches (Task 4), so only Conversation is kept alive
              below — otherwise Briefing's hidden-but-still-in-the-DOM KPI
              coordinate buttons collide with visible text elsewhere (e.g. the
              graph toolbar echoing the same coordinate). */}
          {surface === "briefing" && (
            file ? (
              <Briefing
                fileId={file.fileId}
                fileName={file.fileName}
                onAskQuestion={onAskQuestion}
                onCoordinateClick={onCoordinateClick}
                onOpenGraph={onOpenGraph}
                onFileNotFound={onFileNotFound}
              />
            ) : (
              <WelcomeScreen onAskQuestion={onAskQuestion} />
            )
          )}

          {/* Conversation — the home surface. Every session stays mounted while
              it streams, even when the active pointer moves to another thread. */}
          <div className="h-full" hidden={surface !== "conversation"}>
            <ConversationHost
              activeKey={conversationSessionKey}
              fileId={file?.fileId}
              fileName={file?.fileName}
              projectId={activeProjectId}
              initialQuestion={pendingQuestion}
              onCoordinateClick={onCoordinateClick}
              onOpenInRail={onOpenInRail}
              onLiveTurn={onSessionLiveTurn}
              // The empty state of a workbook-less thread is where a reader
              // without a workbook lands. Only the active session owns the
              // uploader so background sessions never add duplicate file inputs.
              uploader={!file ? <FileUpload ingest={ingest} /> : undefined}
              activeConversationId={conversationId}
              onConversationId={onSessionConversationId}
              onTurnComplete={onSessionTurnComplete}
            />
          </div>

          {/* Graph view — file-gated, mounts/unmounts with `surface` like Briefing
              (only Conversation needs to stay alive in the background). */}
          {surface === "graph" && file && (
            <div className="h-full">
              <GraphView
                fileId={file.fileId}
                cellData={graphCellData}
                onCoordinateClick={onCoordinateClick}
              />
            </div>
          )}
        </div>

        {/* Cell inspector slide-over */}
        {railOpen && (
          <RailSeparator
            // Before the reader has set a width, the CSS `clamp` owns it — and
            // 34% is what that clamp resolves to between its bounds, so the
            // separator reports the width actually on screen rather than a zero
            // it would have had to invent.
            widthPx={railWidth ?? clampRail(mainWidth * 0.34, mainWidth)}
            availablePx={mainWidth}
            onResize={onRailResize}
            controlsId={RAIL_PANEL_ID}
          />
        )}

        {rail && railOpen && (
          <div
            id={RAIL_PANEL_ID}
            // `animate-rail-in` is a `--animate-*` token from `@theme`, whose
            // keyframes travel with it. The rail used to materialise with no
            // motion at all: 360px of the window changing in one frame, with
            // nothing to say where it came from. The global reduced-motion
            // block flattens it for anyone who asked for that.
            // No positioning utilities here: `.platform-inspector` owns that, so the
            // 901px media query can promote it from a phone overlay to a grid
            // child without this className fighting it.
            className="platform-inspector animate-rail-in border-l border-border bg-surface shadow-[var(--shadow-panel)]"
            role="complementary"
            // For a cell this keeps the exact `Cell inspector: {coord}` shape
            // the smoke suite matches on; see `railLabel`.
            aria-label={railLabel(rail)}
          >
            <Rail
              item={rail}
              fileId={file?.fileId}
              onClose={closeRail}
              onCoordinateClick={onCoordinateClick}
              onOpenGraph={onOpenGraph}
            />
          </div>
        )}

        {/* The rail's permanent edge — see RailStrip. Always mounted at desktop
            widths so the lane is visibly part of the shell rather than
            something that materialises out of a click; `display: none` below
            the breakpoint, where the rail is a full-screen drawer instead. */}
        <RailStrip
          cellLabel={railCell?.coordinate}
          toolLabel={railTool?.title}
          active={railOpen ? railSlot : null}
          onToggle={onToggleRailSlot}
          slotRef={registerRailSlot}
        />
      </main>
    </div>

      <CommandPalette
        open={paletteOpen}
        onOpenChange={setPaletteOpen}
        surfaces={navItems.map((n) => ({
          id: n.value,
          label: n.label,
          icon: n.icon,
          disabled: n.disabled,
        }))}
        onSelectSurface={(id) => setSurface(id as Surface)}
        threads={paletteThreads}
        onSelectThread={onSelectThread}
        actions={paletteActions}
      />

      {/* Drop a workbook anywhere. Last in the tree so it paints above the
          shell; transparent to the pointer so the drop still reaches whatever
          is underneath. */}
      <DropOverlay visible={draggingFile} />
    </div>
    </TooltipProvider>
  );
}

/** The provider must sit ABOVE every component that reads it — see `Shell`. */
export default function Page() {
  return (
    <I18nProvider>
      <Shell />
    </I18nProvider>
  );
}

/**
 * A dismissible aside.
 *
 * Was two ~30-line blocks that differed only in which palette they used. Both
 * kept `role="status"`: these announce something that happened (an upload
 * joined an existing project; the backend redacted names from a preview)
 * without stealing focus.
 */
function Notice({
  tone,
  children,
  onDismiss,
  dismissLabel,
}: {
  tone: "accent" | "warn";
  children: React.ReactNode;
  onDismiss: () => void;
  dismissLabel: string;
}) {
  return (
    <Card
      role="status"
      level="flat"
      tone={tone}
      padding="none"
      className={cn(
        "mt-2 flex items-start gap-1.5 px-2.5 py-2 text-xs leading-snug",
        tone === "accent" ? "text-accent" : "text-(--status-warn)",
      )}
    >
      <span className="min-w-0 flex-1">{children}</span>
      <button
        onClick={onDismiss}
        aria-label={dismissLabel}
        className="-m-1 shrink-0 cursor-pointer rounded p-1 border-0 bg-transparent text-current opacity-70 hover:opacity-100 focus-ring"
      >
        <X size={13} strokeWidth={2} aria-hidden />
      </button>
    </Card>
  );
}

// ── Welcome screen ─────────────────────────────────────────────────────────────
//
// Two equally-weighted paths, because the platform is useful either way:
// attach a workbook, or don't and ask anyway. Losing the second path behind a
// disabled nav button was the bug — see docs/frontend.md.

function WelcomeScreen({
  onAskQuestion,
}: {
  onAskQuestion: (question: string) => void;
}) {
  const { t } = useI18n();
  return (
    <div className="platform-welcome flex h-full overflow-auto text-foreground">
      {/* Left — attach a workbook */}
      <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
        <div className="max-w-md">
          <h2 className="m-0 mb-3 text-xl font-bold text-foreground">
            {t("welcome.uploadTitle")}
          </h2>
          <p className="m-0 mb-4 text-md leading-relaxed text-text-secondary">
            {t("welcome.uploadDesc")}
          </p>
          <ul className="m-0 flex list-none flex-col gap-2 p-0 text-base text-text-muted">
            {[
              t("welcome.uploadBullet1"),
              t("welcome.uploadBullet2"),
              t("welcome.uploadBullet3"),
              t("welcome.uploadBullet4"),
            ].map((item, i) => (
              // A list of claims, marked up as a list. It was a run of divs
              // each prefixed with a "·" character standing in for a bullet.
              <li key={i} className="flex gap-2 text-left">
                <Check size={15} strokeWidth={2} aria-hidden className="mt-0.5 shrink-0 text-accent" />
                <span>{item}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>

      {/* Divider with an "or" break, not just a hairline — the two paths are
          equally valid, so the seam should read as a choice, not a fallback. */}
      <div aria-hidden className="platform-welcome-or flex flex-col items-center py-8 text-text-muted">
        <div className="platform-welcome-or-line w-px flex-1 bg-border" />
        <span className="py-2 text-2xs font-bold uppercase tracking-widest">
          {t("welcome.or")}
        </span>
        <div className="w-px flex-1 bg-border" />
      </div>

      {/* Right — ask without a workbook (knowledge-only mode) */}
      <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
        <div className="max-w-md">
          <h2 className="m-0 mb-3 text-xl font-bold text-foreground">
            {t("welcome.askTitle")}
          </h2>
          <p className="m-0 mb-4 text-md leading-relaxed text-text-secondary">
            {t("welcome.askDesc")}
          </p>
          <div className="flex flex-col gap-2">
            {EXAMPLE_QUESTION_KEYS.map((key) => t(key)).map((q) => (
              // The hover used to be four `e.currentTarget.style` mutations on
              // onMouseEnter/onMouseLeave with NO onFocus/onBlur pair, so the
              // highlight existed for a mouse and not for a keyboard. As CSS it
              // covers both, and `focus-visible` gets the ring for free.
              <button
                key={q}
                onClick={() => onAskQuestion(q)}
                className={cn(
                  "min-h-(--tap-target) rounded-lg border border-border bg-surface-raised px-3.5 py-2.5",
                  "cursor-pointer text-left text-base text-foreground",
                  "transition-[border-color,background-color] duration-(--motion-fast) ease-(--ease-out)",
                  "hover:border-accent hover:bg-accent-subtle",
                  "focus-ring",
                )}
              >
                {q}
              </button>
            ))}
          </div>
          <DatasetCredential />
        </div>
      </div>
    </div>
  );
}

/** Grounds "ask without a workbook" in real scale — the BODYE corpus and
 *  reference datasets backing knowledge-only answers, fetched live from
 *  /status rather than hardcoded so it can never drift out of date. */
function DatasetCredential() {
  const { t, locale } = useI18n();
  const [counts, setCounts] = useState<{ components?: number; buildings?: number; climates?: number } | null>(null);

  useEffect(() => {
    import("@/lib/api")
      .then((m) => m.getStatus())
      .then((s) => {
        setCounts({
          components: s.components as number,
          buildings: s.buildings as number,
          climates: s.climate_datasets as number,
        });
      })
      .catch(() => {});
  }, []);

  if (!counts) return null;
  return (
    <p className="mb-0 mt-5 text-2xs text-text-muted">
      {t("welcome.credential", {
        components: counts.components != null ? formatCount(counts.components, locale) : "?",
        buildings: counts.buildings != null ? formatCount(counts.buildings, locale) : "?",
        climates: counts.climates != null ? formatCount(counts.climates, locale) : "?",
      })}
    </p>
  );
}

// ── Status footer ─────────────────────────────────────────────────────────────

type Theme = "system" | "light" | "dark";

function getStoredTheme(): Theme {
  try {
    const t = localStorage.getItem("platform-theme");
    if (t === "light" || t === "dark" || t === "system") return t;
  } catch {
    // storage unavailable — system preference is the fallback anyway
  }
  return "system";
}

function applyTheme(t: Theme) {
  const dark =
    t === "dark" ||
    (t === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
}

/**
 * Tri-state theme (system -> light -> dark), lifted out of the button.
 *
 * It is a hook now because F2 gave the theme two entry points: the control in
 * the top bar and the command palette. Two components each calling their own
 * copy of this state would each hold a different idea of the current theme, and
 * cycling from one would leave the other's label stale — so `Shell` owns it once
 * and hands `cycle` to both.
 *
 * The class on <html> is NOT this state's job and never was: the layout's
 * pre-hydration script sets it before React runs, which is why there is no
 * flash. This only tracks what the control should SAY.
 */
function useTheme() {
  const { t } = useI18n();
  // "system" ON BOTH SIDES, then read the stored pick in an effect. NEVER
  // `getStoredTheme` in the initializer.
  //
  // Third place this rule has had to be applied. `Conversation.tsx` states it —
  // "Hydrated from localStorage in an effect, NEVER in the useState initializer"
  // — and `I18nProvider` needed it too. The server has no localStorage, so
  // `getStoredTheme()` returns "system" there and the reader's real pick here,
  // and every attribute derived from it mismatched. Reported from a real browser:
  //
  //     server: title="Tema del sistema"  aria-label="Tema del sistema"
  //     client: title="Tema oscuro"       aria-label="Tema oscuro"
  const [theme, setTheme] = useState<Theme>("system");
  useEffect(() => {
    const stored = getStoredTheme();
    if (stored !== "system") setTheme(stored);
  }, []);

  // Follow OS changes while in "system" mode.
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => {
      if (getStoredTheme() === "system") applyTheme("system");
    };
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const cycle = useCallback(() => {
    setTheme((current) => {
      const next: Theme =
        current === "system" ? "light" : current === "light" ? "dark" : "system";
      try {
        localStorage.setItem("platform-theme", next);
      } catch {
        // non-persistent mode - still applies for this session
      }
      applyTheme(next);
      return next;
    });
  }, []);

  const label =
    theme === "dark"
      ? t("theme.dark")
      : theme === "light"
      ? t("theme.light")
      : t("theme.system");

  return { theme, cycle, label };
}

function StatusFooter() {
  const { t, locale } = useI18n();
  const [status, setStatus] = useState<{
    model?: string;
    components?: number;
    buildings?: number;
    climates?: number;
  } | null>(null);

  // Fetch status once on mount — best-effort, never blocks
  useEffect(() => {
    import("@/lib/api")
      .then((m) => m.getStatus())
      .then((s) => {
        setStatus({
          model: s.model as string,
          components: s.components as number,
          buildings: s.buildings as number,
          climates: s.climate_datasets as number,
        });
      })
      .catch(() => {});
  }, []);

  return (
    // The two toggles that used to share this row moved to the top bar, so the
    // footer is text only and gets the full width. It was clipping before: the
    // model name was truncated on one line and the corpus counts wrapped onto
    // three, inside a fixed-height strip.
    <div
      className="shrink-0 border-t border-border px-3 py-2.5 text-2xs leading-relaxed text-text-muted"
      aria-label={t("shell.backendStatus")}
    >
      {status ? (
        <>
          <p className="m-0 truncate font-medium text-text-secondary" title={status.model}>
            {status.model}
          </p>
          <p className="m-0 text-pretty">
            {t("footer.corpus", {
              components: status.components != null ? formatCount(status.components, locale) : "?",
              buildings: status.buildings != null ? formatCount(status.buildings, locale) : "?",
              climates: status.climates != null ? formatCount(status.climates, locale) : "?",
            })}
          </p>
        </>
      ) : (
        <p className="m-0">{t("footer.connecting")}</p>
      )}
    </div>
  );
}
