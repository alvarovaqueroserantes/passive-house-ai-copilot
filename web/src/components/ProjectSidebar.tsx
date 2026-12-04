"use client";

/**
 * Projects → their conversations, with loose conversations (no workbook) in
 * their own group — the shell Alvaro asked for on 2026-08-24: "el frontend
 * debe reflejar esto" once a workbook resolves to a project instead of a bare
 * file id. Before this, the sidebar was a flat thread list with no notion
 * that two threads shared a workbook, or that re-attaching one should not
 * spawn a second project (ai-svc/app/phpp_projects.py is what makes that
 * true server-side; this component is where a user can SEE it is true).
 *
 * Data ownership: this is the one place that loads every project and every
 * thread — ConversationList.tsx (both here, nested per project, and for the
 * loose group) is now a pure view over whatever slice it is handed. Grouping
 * prefers `ConversationSummary.project_id` when the backend sends it (cheap,
 * one round trip); a project whose expected threads do not show up that way
 * falls back to GET /phpp-projects/{pid}'s own authoritative `conversations`
 * list the first time it is expanded — the locked contract promises that
 * field, not that every conversations listing echoes project_id, so this
 * component does not assume either way.
 *
 * Section ORDER is deliberate (reviewer, 2026-08-24): projects render first,
 * loose conversations second, because the panel's job is "Projects → their
 * conversations, with loose ones in their own group" — not the reverse. On a
 * real account with many loose threads and few projects, rendering loose
 * first pushed every project below the fold; the fix is ordering, not a cap
 * on the loose list (a cap would just hide history, which CLAUDE.md treats
 * as a feature loss).
 */

import { useCallback, useEffect, useRef, useState } from "react";

import {
  ApiError,
  deletePhppProject,
  getPhppProject,
  listConversations,
  listPhppProjects,
  renamePhppProject,
  type ConversationSummary,
} from "@/lib/api";
import { ChevronRight, FileSpreadsheet, X } from "lucide-react";
import { cn } from "@/lib/cn";
import { Eyebrow } from "@/components/ui";
import { ConfirmDialog } from "./ConfirmDialog";
import { useI18n } from "@/lib/i18n";
import type { PhppProject } from "@/lib/types";
import { ConversationList } from "./ConversationList";
import type { ConversationSessionSnapshot } from "./ConversationHost";

export interface ActiveFileRef {
  fileId: string;
  fileName: string;
}

interface Props {
  activeConversationId?: string;
  /** The project behind the currently attached file, if known — auto-expands
   *  and highlights that group so a fresh upload is visibly "where you are". */
  activeProjectId?: string;
  /** Open a thread with whatever project/file context it already has attached
   *  (the loose group, and the "project not loaded" fallback group, both use
   *  this — neither knows a workbook to attach). Also receives `undefined`
   *  when the row just deleted was the active thread, so the parent can
   *  clear it out of view (see ConversationList's `onDelete`). */
  onSelectThread: (cid: string | undefined) => void;
  /** Open a thread that belongs to a project, ALSO attaching that project's
   *  primary workbook — opening an existing thread inside a project must put
   *  you back in that project's context (Briefing/Graph view enabled, ?file=
   *  and ?project= in the URL), not just replay its messages. */
  onSelectProjectThread: (cid: string, file: ActiveFileRef, projectId: string) => void;
  /** Start a conversation with no workbook — the top-level, always-available
   *  action (knowledge-only mode is first-class, not a fallback). */
  onNewLooseThread: () => void;
  /** Start a fresh thread grounded on a project's primary workbook, without
   *  re-uploading it — the file id is already known. */
  onOpenProjectFile: (file: ActiveFileRef, projectId: string) => void;
  /** Bumped whenever a turn finishes, so titles/order/counts refresh. */
  refreshKey?: number;
  /** Present only on a narrow viewport (see page.tsx's responsive shell) —
   *  renders a close affordance and is called after any row selection so the
   *  drawer gets out of the way once its job is done. */
  onRequestClose?: () => void;
  /** Hands the rows this component just loaded to the shell, so the command
   *  palette can search them WITHOUT a second fetch.
   *
   *  This component is documented as the single place that loads projects and
   *  conversations, and that is worth keeping: a palette with its own fetch
   *  would drift out of step with the list on screen — different sort, a
   *  rename applied to one and not the other — and there would be no way to
   *  tell which one was right. Lifting the result is how the palette stays a
   *  view of the same data. */
  onDataLoaded?: (data: { projects: PhppProject[]; threads: ConversationSummary[] }) => void;
  /** Completed turns from sessions that finished while another thread was open. */
  backgroundNotifications?: ConversationSessionSnapshot[];
  /** Number of sessions still streaming outside the active thread. */
  backgroundRunning?: number;
  onOpenBackgroundNotification?: (snapshot: ConversationSessionSnapshot) => void;
}

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return fallback;
}

export function ProjectSidebar({
  activeConversationId,
  activeProjectId,
  onSelectThread,
  onSelectProjectThread,
  onNewLooseThread,
  onOpenProjectFile,
  refreshKey,
  onRequestClose,
  onDataLoaded,
  backgroundNotifications = [],
  backgroundRunning = 0,
  onOpenBackgroundNotification,
}: Props) {
  const { t } = useI18n();
  const [projects, setProjects] = useState<PhppProject[]>([]);
  const [allThreads, setAllThreads] = useState<ConversationSummary[]>([]);
  const [detailCache, setDetailCache] = useState<Record<string, ConversationSummary[]>>({});
  // Read inside `reload` without making it depend on `expanded`: `reload` is
  // called from effects, and adding `expanded` to its deps would refetch the
  // whole sidebar on every expand/collapse.
  const expandedRef = useRef<Record<string, boolean>>({});
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  useEffect(() => {
    expandedRef.current = expanded;
  }, [expanded]);
  const [renamingProject, setRenamingProject] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  // Surfaces a failed rename/delete instead of the button just quietly doing
  // nothing — reproduced by the reviewer with DELETE→500 and PATCH→409, both
  // uncaught, both leaving the UI looking like a dead control.
  const [actionError, setActionError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const bump = useCallback(() => setTick((n) => n + 1), []);
  // Held in a ref, not in `reload`'s dependency list: an inline arrow from the
  // parent is a new function every render, and depending on it would make
  // `reload` new every render, and the effect below would refetch the whole
  // sidebar in a loop.
  const onDataLoadedRef = useRef(onDataLoaded);
  useEffect(() => {
    onDataLoadedRef.current = onDataLoaded;
  }, [onDataLoaded]);

  const reload = useCallback(async () => {
    // Two independent calls, not Promise.all: a backend that has not yet
    // migrated in phpp_projects.py (404 on /phpp-projects) must not also take
    // down the plain conversation list — that list worked before projects
    // existed and a partial deploy is not a reason to regress it. Each half
    // keeps whatever it last loaded successfully on a fresh failure, so a
    // transient error does not flash the sidebar empty.
    const results = await Promise.allSettled([listPhppProjects(100), listConversations(100)]);
    const [projResult, threadResult] = results;
    let anyFailed = false;

    if (projResult.status === "fulfilled") {
      setProjects([...projResult.value].sort((a, b) => b.updated_at - a.updated_at));
    } else {
      anyFailed = true;
    }

    if (threadResult.status === "fulfilled") {
      setAllThreads(threadResult.value);
      // A reload means something changed. Drop the per-project detail for any
      // group that is currently open so it is refetched rather than trusted —
      // the cheap half of the same staleness bug above, and the reason a newly
      // created thread appeared under "sueltas" until a page reload.
      setDetailCache((prev) => {
        const next: Record<string, ConversationSummary[]> = {};
        for (const [pid, threads] of Object.entries(prev)) {
          if (!expandedRef.current[pid]) next[pid] = threads;
        }
        return next;
      });
    } else {
      anyFailed = true;
    }

    // Quiet, same posture as the old flat list's own load failure — the rest
    // of the shell still works without a sidebar.
    setError(anyFailed ? t("sidebar.loadError") : null);

    // Publish whatever DID load. Reported per half, not all-or-nothing, for the
    // same reason the two calls are independent above: a 404 on /phpp-projects
    // must not also empty the palette's thread list.
    onDataLoadedRef.current?.({
      projects: projResult.status === "fulfilled" ? projResult.value : [],
      threads: threadResult.status === "fulfilled" ? threadResult.value : [],
    });
  }, [t]);

  useEffect(() => {
    void reload();
  }, [reload, refreshKey, tick]);

  // Auto-expand the project behind the file currently attached, so attaching
  // a workbook visibly lands you inside its group instead of leaving you to
  // find it.
  useEffect(() => {
    if (activeProjectId) {
      setExpanded((prev) => (prev[activeProjectId] ? prev : { ...prev, [activeProjectId]: true }));
    }
  }, [activeProjectId]);

  // A failed rename/delete stays visible briefly, then clears itself — same
  // posture as page.tsx's join notice, not a permanent banner.
  useEffect(() => {
    if (!actionError) return;
    const t = setTimeout(() => setActionError(null), 6000);
    return () => clearTimeout(t);
  }, [actionError]);

  // Fetch the authoritative conversation list for a project the first time it
  // is expanded (or re-expanded after a change invalidated the cache).
  const ensureDetail = useCallback(async (pid: string) => {
    try {
      const detail = await getPhppProject(pid);
      setDetailCache((prev) => ({ ...prev, [pid]: detail.conversations ?? [] }));
    } catch {
      // Leave the flat-list grouping (if any) as the fallback rather than
      // blocking the group open on a transient error.
    }
  }, []);

  // The fetch used to live INSIDE the setExpanded updater — harmless in
  // production, but React (StrictMode, dev) invokes an updater twice, which
  // measured as two identical GET /phpp-projects/{pid} requests per expand.
  // Reading `expanded` from the closure and firing the fetch in the handler
  // body (not the updater) makes it a normal single-shot side effect.
  const toggle = useCallback(
    (pid: string) => {
      const willOpen = !expanded[pid];
      setExpanded((prev) => ({ ...prev, [pid]: willOpen }));
      if (willOpen && !detailCache[pid]) void ensureDetail(pid);
    },
    [expanded, detailCache, ensureDetail],
  );

  const onProjectChanged = useCallback(
    (pid: string) => {
      void ensureDetail(pid);
      bump();
    },
    [ensureDetail, bump],
  );

  // Project delete asks with the app's own ConfirmDialog (A14) — the native
  // confirm() is replaced app-wide; the dialog stresses that conversations are
  // DETACHED, never deleted.
  const [confirmDelete, setConfirmDelete] = useState<{
    title: string;
    message: string;
    confirmLabel: string;
    onConfirm: () => void;
  } | null>(null);

  const onDeleteProject = useCallback(
    (p: PhppProject) => {
      const label = p.name || "este proyecto";
      setConfirmDelete({
        title: t("sidebar.deleteProjectTitle"),
        message: t("sidebar.deleteProjectMsg", { title: label }),
        confirmLabel: t("common.delete"),
        onConfirm: () => {
          setConfirmDelete(null);
          void (async () => {
            try {
              await deletePhppProject(p.id);
              bump();
            } catch (err) {
              setActionError(errorMessage(err, `No se pudo borrar «${label}».`));
            }
          })();
        },
      });
    },
    [bump],
  );

  const commitRenameProject = useCallback(
    async (pid: string, previousName: string) => {
      const name = draft.trim();
      setRenamingProject(null);
      if (!name || name === previousName) return;
      try {
        await renamePhppProject(pid, name);
        bump();
      } catch (err) {
        setActionError(errorMessage(err, t("sidebar.renameProjectFailed")));
      }
    },
    [draft, bump],
  );

  const projectIds = new Set(projects.map((p) => p.id));
  const byProject: Record<string, ConversationSummary[]> = {};
  const loose: ConversationSummary[] = [];
  // A thread carrying a project_id that is not in the currently-loaded
  // project list is NOT impossible — it happens on a transient 5xx from
  // GET /phpp-projects, on first paint before that call resolves, and for
  // any project outside listPhppProjects(100)'s page. Dropping it from both
  // groups (the previous behaviour) made those threads unreachable from the
  // sidebar with no signal why. They render in their own group instead.
  const orphaned: ConversationSummary[] = [];
  for (const t of allThreads) {
    if (!t.project_id) {
      loose.push(t);
    } else if (projectIds.has(t.project_id)) {
      (byProject[t.project_id] ??= []).push(t);
    } else {
      orphaned.push(t);
    }
  }

  // The authoritative per-project list wins ONLY while it is at least as complete
  // as the flat list we just refetched. Without that second condition a thread
  // that joined a project after its group was expanded was unreachable for the
  // rest of the session: `detailCache[pid]` is set once on expand, nothing ever
  // invalidated it, and a cached array is never nullish — so the stale list beat
  // the fresh grouping permanently. Reproduced by the reviewer with mocked
  // routes; the failure is silent, which is the worst kind for a navigation
  // control. Comparing lengths keeps the detail's richer ordering in the normal
  // case and falls back the moment the flat list knows about a thread it does
  // not.
  const threadsFor = (p: PhppProject): ConversationSummary[] => {
    const detail = detailCache[p.id];
    const flat = byProject[p.id];
    if (detail && (!flat || flat.length <= detail.length)) return detail;
    return flat ?? detail ?? [];
  };

  const sectionHeaderStyle: React.CSSProperties = {
    fontSize: "0.68rem",
    letterSpacing: "0.09em",
    textTransform: "uppercase",
    color: "var(--col-text-muted)",
    fontWeight: 600,
    margin: "0.4rem 0.25rem 0.3rem",
  };

  return (
    <section
      aria-label={t("sidebar.title")}
      className="flex min-h-0 flex-1 flex-col border-t border-border"
    >
      <header className="flex items-center justify-between px-3 pb-1.5 pt-2.5">
        <Eyebrow>{t("sidebar.history")}</Eyebrow>
        {onRequestClose && (
          <button
            className="platform-sidebar-close size-11 shrink-0 items-center justify-center rounded-md border-0 bg-transparent text-text-secondary hover:bg-surface-sunken hover:text-foreground cursor-pointer focus-ring"
            onClick={onRequestClose}
            aria-label={t("sidebar.closePanel")}
            title={t("sidebar.closePanel")}
          >
            {/* Was a 20x21 "x" glyph — under half the 44px a thumb needs, and
                the drawer's only way out on a phone. */}
            <X size={18} strokeWidth={1.5} aria-hidden />
          </button>
        )}
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-2 pb-2">
        {error && (
          <p className="mx-1 my-1.5 text-xs text-text-muted">{error}</p>
        )}
        {actionError && (
          <p
            role="alert"
            className="mx-0.5 mb-2 mt-1 rounded-md border border-(--status-fail-border) bg-(--status-fail-bg) px-2 py-1.5 text-xs text-(--status-fail)"
          >
            {actionError}
          </p>
        )}

        {backgroundRunning > 0 && (
          <p
            role="status"
            className="mx-0.5 mb-2 rounded-md border border-border bg-surface-sunken px-2 py-1.5 text-xs text-text-muted"
          >
            {t(backgroundRunning === 1 ? "sidebar.backgroundRunningOne" : "sidebar.backgroundRunningMany", {
              n: backgroundRunning,
            })}
          </p>
        )}

        {backgroundNotifications.length > 0 && (
          <div
            role="status"
            className="mx-0.5 mb-2 rounded-md border border-accent bg-accent-subtle px-2 py-2"
          >
            <p className="m-0 text-xs font-semibold text-foreground">
              {t(
                backgroundNotifications.length === 1
                  ? "sidebar.backgroundReadyOne"
                  : "sidebar.backgroundReadyMany",
                { n: backgroundNotifications.length },
              )}
            </p>
            <div className="mt-1 flex flex-col gap-0.5">
              {backgroundNotifications.map((snapshot) => (
                <button
                  key={snapshot.key}
                  type="button"
                  onClick={() => onOpenBackgroundNotification?.(snapshot)}
                  className="min-h-9 truncate rounded-md border-0 bg-transparent px-1 text-left text-xs font-semibold text-accent hover:bg-accent-subtle focus-ring"
                >
                  {snapshot.title || t("sidebar.backgroundOpen")}
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Projects — the front door of the panel, per Alvaro's 2026-08-24
            "Projects → their conversations". Each groups the threads that
            reason over the same workbook(s), per phpp_projects.py's
            fingerprint dedup. */}
        <div style={sectionHeaderStyle}>{t("sidebar.projects")}</div>

        {projects.length === 0 && !error && (
          <p className="mx-1 mb-2.5 mt-1.5 text-xs text-text-muted">{t("sidebar.attachHint")}</p>
        )}

        {projects.map((p) => {
          const isOpen = !!expanded[p.id];
          const isActive = p.id === activeProjectId;
          const primary = p.files[0];
          const extra = p.files.length - 1;
          return (
            <div key={p.id} className="mb-1">
              <div
                className={cn(
                  "flex items-center gap-1 rounded-md border-l-[3px]",
                  isActive
                    ? "border-l-accent bg-accent-subtle"
                    : "border-l-transparent bg-transparent",
                )}
              >
                <button
                  onClick={() => toggle(p.id)}
                  aria-expanded={isOpen}
                  aria-label={t(isOpen ? "sidebar.collapse" : "sidebar.expand", { name: p.name })}
                  className="flex size-8 shrink-0 items-center justify-center rounded-md border-0 bg-transparent text-text-muted hover:bg-surface-sunken hover:text-foreground cursor-pointer focus-ring"
                >
                  {/* Was a rotated "▶" glyph at 28x15. A chevron that points
                      down when open needs no transform and no glyph. */}
                  <ChevronRight
                    size={14}
                    strokeWidth={2}
                    aria-hidden
                    className="transition-transform duration-(--motion-fast) ease-(--ease-out)"
                    style={{ transform: isOpen ? "rotate(90deg)" : undefined }}
                  />
                </button>

                {renamingProject === p.id ? (
                  <input
                    autoFocus
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    onBlur={() => void commitRenameProject(p.id, p.name)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") void commitRenameProject(p.id, p.name);
                      if (e.key === "Escape") setRenamingProject(null);
                    }}
                    aria-label={t("sidebar.renameProject")}
                    className="min-h-9 min-w-0 flex-1 rounded-md border border-accent bg-surface px-2 text-base text-foreground focus-ring"
                  />
                ) : (
                  <button
                    onClick={() => toggle(p.id)}
                    onDoubleClick={() => {
                      setRenamingProject(p.id);
                      setDraft(p.name);
                    }}
                    title={t("sidebar.renameHint", { name: p.name })}
                    className={cn(
                      "min-h-9 min-w-0 flex-1 truncate border-0 bg-transparent py-2 text-left text-base font-semibold",
                      "cursor-pointer focus-ring",
                      isActive ? "text-accent" : "text-foreground",
                    )}
                  >
                    {p.name}
                  </button>
                )}

                <button
                  onClick={() => onDeleteProject(p)}
                  aria-label={t("sidebar.deleteAria", { title: p.name })}
                  title={t("sidebar.deleteProjectMsg", { title: p.name })}
                  className="flex size-8 shrink-0 items-center justify-center rounded-md border-0 bg-transparent text-text-muted hover:bg-surface-sunken hover:text-(--status-fail) cursor-pointer focus-ring"
                >
                  <X size={15} strokeWidth={1.75} aria-hidden />
                </button>
              </div>

              {/* Workbook badge + count — the "this is one/several files"
                  fact a project exists to carry. */}
              <div
                className="mb-1 ml-7 flex items-center gap-1 overflow-hidden text-2xs text-text-muted"
                title={p.files.map((f) => f.filename).join(", ")}
              >
                <FileSpreadsheet size={11} strokeWidth={1.5} aria-hidden className="shrink-0" />
                <span className="truncate">
                  {primary?.filename ?? "—"}
                  {extra > 0 ? ` +${extra} más` : ""}
                </span>
                <span className="tabular shrink-0">· {p.conversation_count}</span>
              </div>

              {isOpen && (
                <div className="ml-6">
                  <ConversationList
                    threads={threadsFor(p)}
                    activeId={activeConversationId}
                    onSelect={(cid) => {
                      if (cid === undefined) {
                        // The "delete active thread" reset path — no project
                        // to (re)attach, just close the now-gone thread.
                        onSelectThread(undefined);
                      } else if (primary) {
                        // Opening an EXISTING thread inside a project must
                        // put you back in that project's context — Briefing
                        // and Graph view are scoped to `file`, and neither
                        // was reachable from here before (reviewer,
                        // 2026-08-24): clicking a project thread left
                        // `file`/`activeProjectId` untouched.
                        onSelectProjectThread(cid, { fileId: primary.file_id, fileName: primary.filename }, p.id);
                      } else {
                        onSelectThread(cid);
                      }
                      onRequestClose?.();
                    }}
                    onNew={
                      primary
                        ? () => {
                            onOpenProjectFile({ fileId: primary.file_id, fileName: primary.filename }, p.id);
                            onRequestClose?.();
                          }
                        : undefined
                    }
                    newLabel={t("sidebar.newInProject")}
                    onChanged={() => onProjectChanged(p.id)}
                    emptyLabel={t("sidebar.noThreads")}
                    dense
                  />
                </div>
              )}
            </div>
          );
        })}

        {/* Threads whose project_id points somewhere the sidebar could not
            (yet, or right now) load — see the orphaned/byProject split above.
            Shown, not dropped: an unreachable thread with no explanation is
            worse than one sitting in an honestly-labelled group. */}
        {orphaned.length > 0 && (
          <>
            <div style={sectionHeaderStyle} className="border-t border-border-subtle pt-2">
              {t("sidebar.projectUnavailable")}
            </div>
            <ConversationList
              threads={orphaned}
              activeId={activeConversationId}
              onSelect={(cid) => {
                onSelectThread(cid);
                onRequestClose?.();
              }}
              onChanged={bump}
              emptyLabel=""
              dense
            />
          </>
        )}

        {/* Loose conversations — no workbook attached. First-class, not a
            fallback: knowledge-only mode is a supported way to use the
            platform, so this group always shows, even empty. Second in the
            panel by design (see the file header comment) — it can be the
            longest list a heavy user has, and it must never push the actual
            projects below the fold. */}
        <div style={sectionHeaderStyle} className="border-t border-border-subtle pt-2">
          {t("sidebar.loose")}
        </div>
        <ConversationList
          threads={loose}
          activeId={activeConversationId}
          onSelect={(cid, projectId) => {
            // SEARCH CUTS ACROSS PROJECTS, SO THIS LIST NO LONGER ONLY HOLDS
            // LOOSE THREADS, AND ROUTING BY WHICH LIST IT IS BECAME WRONG.
            //
            // `GET /conversations?q=` is account-wide — it takes no
            // `project_id` — so a result row here is routinely a PROJECT
            // thread. `onSelectThread` sets the conversation id and nothing
            // else: not `file`, not `activeProjectId`. Measured consequence,
            // traced to the wire: `Conversation` receives `fileId={file?.fileId}`,
            // `ask()` sends `body.file_id`, and `_grounding`'s precedence is
            // `file_ids > file_id > the conversation's project files` — so with
            // workbook X open, searching and clicking project Y's thread
            // **recalculates X inside Y's thread and cites it**, while Briefing
            // and Graph keep showing X.
            //
            // That is the defect the per-project instance above records as fixed
            // on 2026-08-24; search reopened it from a different direction. The
            // row already carries `project_id` (`ConversationSummary`), so the
            // information to route correctly was present and unused.
            const proj = projectId
              ? projects.find((x) => x.id === projectId)
              : undefined;
            const primary = proj?.files?.[0];
            if (cid !== undefined && proj && primary) {
              onSelectProjectThread(
                cid, { fileId: primary.file_id, fileName: primary.filename }, proj.id);
            } else {
              onSelectThread(cid);
            }
            onRequestClose?.();
          }}
          onNew={() => {
            onNewLooseThread();
            onRequestClose?.();
          }}
          newLabel={t("sidebar.newConversation")}
          onChanged={bump}
          emptyLabel={t("sidebar.noLoose")}
        />
      </div>

      {confirmDelete && (
        <ConfirmDialog
          options={confirmDelete}
          onConfirm={confirmDelete.onConfirm}
          onCancel={() => setConfirmDelete(null)}
        />
      )}
    </section>
  );
}
