"use client";

/**
 * A thread list — rows only, no fetching of its own.
 *
 * Until 2026-08-23 the client could only ever be in ONE conversation: the
 * backend has had full CRUD since before the rebuild, but nothing in the UI
 * called it, so there was no way to start a second thread or return to an
 * earlier one — the platform's own history was unreachable from the platform.
 *
 * Refactored 2026-08-24 (projects unit) from a self-fetching component into a
 * controlled one: ProjectSidebar.tsx is now the single place that loads
 * threads (once, for everything — loose AND every project's own list) and
 * groups them, and this component renders whichever slice it is handed. The
 * same row rendering, rename-on-dblclick and delete-behind-confirm now serve
 * both the "no workbook" group and every project's nested thread list instead
 * of two copies of the same 120 lines drifting apart.
 *
 * Every call here is scoped server-side to the caller's identity (see
 * `ai-svc/app/identity.py`), so this component never filters by owner and
 * never needs to know who is asking. What it is handed is, by construction,
 * yours.
 *
 * ── search (2026-08-27) ─────────────────────────────────────────────────────
 * The one exception to "no fetching of its own", and it is deliberate.
 *
 * `GET /conversations` has accepted `q=` since before the rebuild — declared in
 * main.py, implemented owner-scoped and parameterised in
 * `conversations.search_conversations` — and NOTHING in the client had ever
 * passed it. Meanwhile ProjectSidebar loads `listConversations(100)`, so on an
 * account with 371 threads roughly 271 of them were unreachable by any means in
 * the UI: not by scrolling, not by filtering, not at all. A box on an endpoint
 * that already works reaches them, which is why this unit adds a reader rather
 * than a second search implementation.
 *
 * Why the fetch lives HERE and not in the parent, given the 2026-08-24 refactor
 * that made this a pure view: the parent's job is GROUPING (projects, orphans,
 * loose) and `q=` cuts across all three — the endpoint has no `project_id`
 * parameter, so a searched result set is not a group and cannot be handed down
 * as one. Search is a MODE of the list, not another slice of it, so it owns its
 * own state and its own request. The controlled path is untouched: with an
 * empty box this component still renders exactly the `threads` it is handed and
 * issues no request at all.
 *
 * Why only ONE box appears in the sidebar: `searchable` defaults to `!dense`,
 * and `dense` is precisely "nested inside a project group" (ProjectSidebar
 * passes it for every per-project list and for the orphan list, and omits it
 * only for the top-level loose list). That is not a coincidence being exploited
 * — it is the same distinction the endpoint makes. A per-project box would be a
 * lie: `q=` is account-wide and cannot be scoped to one project. The results
 * header says so out loud (`sidebar.searchOne`/`searchMany`), because the box
 * renders under the "Loose conversations" heading and its results are not
 * limited to loose threads.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import {
  deleteConversation,
  listConversations,
  renameConversation,
  type ConversationSummary,
} from "@/lib/api";
import { ConfirmDialog } from "./ConfirmDialog";
import { Plus, X } from "lucide-react";
import { cn } from "@/lib/cn";
import { useI18n } from "@/lib/i18n";
import { formatDate } from "@/lib/format";
import type { Locale } from "@/lib/i18n";

/**
 * Every dictionary key the search UI can render, exported so the parity gate in
 * ConversationList.test.tsx iterates the real list instead of a hand-copied one
 * — the same reason PhaseStrip.tsx exports `STAGE_KEYS`. A list copied into the
 * test passes on the day a seventh key lands and says nothing about it.
 */
export const SEARCH_KEYS = [
  "sidebar.searchPlaceholder",
  "sidebar.searchAria",
  "sidebar.searchClear",
  "sidebar.searchBusy",
  "sidebar.searchNone",
  "sidebar.searchOne",
  "sidebar.searchMany",
  "sidebar.searchManyAtCap",
  "sidebar.searchFailed",
] as const;

/**
 * How long the box waits after the last keystroke before asking the server.
 *
 * 250 ms, chosen against this deployment and not from habit. The backend is ONE
 * uvicorn worker on a 4 vCPU VPS (Qdrant is single-writer, so there cannot be a
 * second) and that worker also serves `/ask`, whose turns run for minutes;
 * `search_conversations` runs on the anyio threadpool behind
 * `conversations._lock`, the same global write lock a turn needs to persist
 * itself. Un-debounced, a 12-character query is 12 round trips contending that
 * lock. At 250 ms an ordinary typing burst collapses to one or two, and it sits
 * under the ~300 ms mark where an incremental filter starts to feel like it is
 * lagging behind the cursor.
 */
export const SEARCH_DEBOUNCE_MS = 250;

/**
 * Row cap for a SEARCH request. 200, deliberately not the sidebar loader's 100:
 * search is the one path whose JOB is to reach past that cap — the 271 threads
 * it exists to recover are exactly the ones the loader already dropped — so
 * reusing 100 would leave them unreachable by a different route. The endpoint
 * allows up to 500 (`Query(default=50, ge=1, le=500)` in main.py); 200 stops a
 * one-letter query from serialising an entire account through the single
 * worker. A constant and not a prop, because no caller has a reason to differ
 * and a knob nobody turns is one more thing that can drift from its comment.
 */
// The endpoint's own ceiling (`main.py`, `le=500`), not a page size we invented.
//
// This was 200, and the header printed the row count as "N matches" — so an
// account with 371 matching threads was told "200 matches" and 171 stayed
// unreachable, which is the very problem the box was added to solve. A number
// the UI prints is a claim; a page size is not a count.
//
// At 500 the response covers the measured production account exactly (371). If
// an account ever exceeds it the header says so rather than printing the cap as
// a total -- see `atCap` below.
export const SEARCH_LIMIT = 500;

interface Props {
  threads: ConversationSummary[];
  /** The thread currently open, if any. */
  activeId?: string;
  /** Open a thread. Also called with `undefined` when the row just deleted
   *  was the active one — see `onDelete` below — so the parent can clear the
   *  now-gone thread out of view instead of leaving a stale transcript on
   *  screen pointed at a conversation id the server no longer has. */
  // The row's `project_id` rides along, because search cuts across
  // projects: a result in the loose list is routinely a PROJECT thread,
  // and the parent cannot tell from the list it is rendering. Optional,
  // so the callers that do not need it are untouched.
  onSelect: (cid: string | undefined, projectId?: string) => void;
  /** Shown as the "+" affordance when present — what "new thread in this
   *  scope" means differs by caller (a bare thread for the loose group, a
   *  thread grounded on the project's file for a project group), so the
   *  behaviour lives in the parent, not here. */
  onNew?: () => void;
  newLabel?: string;
  /** Re-run after a rename or delete completes, so the parent (which owns the
   *  actual list) can refetch and this component stays a pure view. */
  onChanged?: () => void;
  emptyLabel?: string;
  /** Slightly tighter row padding for lists nested inside a project group. */
  dense?: boolean;
  /** Whether this list carries its own search box. Defaults to `!dense` — see
   *  the file header for why that is the right seam and not a coincidence.
   *  Explicit so a caller can opt out (or a future project-scoped `q=` opt in)
   *  without this component having to guess. */
  searchable?: boolean;
}

function relativeTime(
  t: (key: string, vars?: Record<string, string | number>) => string,
  epochSeconds: number,
  // The APP's locale, not the browser's — `toLocaleDateString()` with no
  // argument was the last site still asking the machine instead of the reader.
  locale: Locale,
): string {
  const secs = Math.max(0, Date.now() / 1000 - epochSeconds);
  if (secs < 90) return t("time.now");
  const mins = Math.round(secs / 60);
  if (mins < 60) return t("time.min", { n: mins });
  const hours = Math.round(mins / 60);
  if (hours < 24) return t("time.hour", { n: hours });
  const days = Math.round(hours / 24);
  return days < 7 ? t("time.day", { n: days }) : t("time.date", { date: formatDate(epochSeconds, locale) });
}

export function ConversationList({
  threads,
  activeId,
  onSelect,
  onNew,
  // Defaulted in the BODY, not here: a parameter default cannot call `t`, so
  // these two were hardcoded Spanish on a component every other label of which
  // goes through the dictionary. Every current caller passes them (`""` among
  // them, which `??` preserves and a parameter default also would), so this was
  // debt waiting for the first caller that did not.
  newLabel: newLabelProp,
  onChanged,
  emptyLabel: emptyLabelProp,
  dense = false,
  // Bound after `dense`, so the default can read it. Ordering in the pattern is
  // load-bearing here.
  searchable = !dense,
}: Props) {
  const { t, locale } = useI18n();
  const newLabel = newLabelProp ?? t("sidebar.newConversationLabel");
  const emptyLabel = emptyLabelProp ?? t("sidebar.noneYet");
  const [busy, setBusy] = useState(false);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [draft, setDraft] = useState("");

  // ── search state ──────────────────────────────────────────────────────────
  const [query, setQuery] = useState("");
  /** `null` = no answer yet for the current query. Distinguishing that from
   *  `[]` is the whole difference between "Searching…" and "no matches", and
   *  rendering the second while the first is true is how a working search comes
   *  to look broken. */
  const [results, setResults] = useState<ConversationSummary[] | null>(null);
  const [searchFailed, setSearchFailed] = useState(false);
  /** Bumped by a rename/delete so a search re-runs against the changed titles
   *  instead of showing the row under its old name until the box is retyped. */
  const [changeNonce, setChangeNonce] = useState(0);
  /** Monotonic request id. The debounce cancels PENDING queries; this discards
   *  a response that already left. Without it, a slow "a" landing after a fast
   *  "ab" repaints the list with results for a query the box no longer holds —
   *  and the box, being the only thing on screen, would look simply wrong. */
  const seqRef = useRef(0);

  const trimmed = query.trim();
  const searching = searchable && trimmed !== "";

  useEffect(() => {
    if (!searchable) return;
    const q = query.trim();
    if (!q) {
      // Invalidate anything in flight, then fall straight back to the handed
      // list. An empty box must show the plain list, never an empty one: a
      // search box that blanks the sidebar when you clear it is worse than no
      // search box.
      seqRef.current += 1;
      setResults(null);
      setSearchFailed(false);
      return;
    }
    const handle = setTimeout(() => {
      const seq = ++seqRef.current;
      void (async () => {
        try {
          const found = await listConversations(SEARCH_LIMIT, q);
          if (seq !== seqRef.current) return;
          setResults(found);
          setSearchFailed(false);
        } catch {
          if (seq !== seqRef.current) return;
          setResults([]);
          setSearchFailed(true);
        }
      })();
    }, SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(handle);
  }, [query, searchable, changeNonce]);

  /** Tell the parent something changed AND re-run any live search, so a renamed
   *  or deleted row does not linger in the result set the parent cannot refresh
   *  (the parent owns `threads`; it does not own `results`). */
  const notifyChanged = useCallback(() => {
    setChangeNonce((n) => n + 1);
    onChanged?.();
  }, [onChanged]);

  const handleNew = useCallback(async () => {
    if (!onNew) return;
    setBusy(true);
    try {
      onNew();
    } finally {
      setBusy(false);
    }
  }, [onNew]);

  // Confirm-then-delete: the native window.confirm is replaced by the app's
  // own ConfirmDialog (A14) — destructive actions must ask with the product's
  // surface, and the dialog's Cancel is pre-focused.
  const [confirm, setConfirm] = useState<{
    title: string;
    message: string;
    confirmLabel: string;
    tone?: "default" | "danger";
    onConfirm: () => void;
  } | null>(null);

  const onDelete = useCallback(
    (cid: string, title: string) => {
      setConfirm({
        title: t("sidebar.deleteThreadTitle"),
        message: t("sidebar.deleteThreadMsg", { title }),
        confirmLabel: t("common.delete"),
        tone: "danger" as const,
        onConfirm: () => {
          setConfirm(null);
          void (async () => {
            await deleteConversation(cid);
            // Reproduced live (reviewer, 2026-08-24): deleting the thread you
            // are CURRENTLY IN used to leave `main` rendering its full
            // transcript while the row vanished from the sidebar — the URL
            // kept `?conversation=`, so the next message would silently open
            // a brand-new conversation server-side (ai-svc/app/main.py finds
            // no such row for this owner) while the screen still showed the
            // deleted thread's history. Clearing the active id here, BEFORE
            // onChanged() refetches, closes that gap.
            if (cid === activeId) onSelect(undefined);
            notifyChanged();
          })();
        },
      });
    },
    [activeId, notifyChanged, onSelect, t],
  );

  const commitRename = useCallback(
    async (cid: string) => {
      const title = draft.trim();
      setRenaming(null);
      if (!title) return;
      await renameConversation(cid, title);
      notifyChanged();
    },
    [draft, notifyChanged],
  );

  const rowPad = dense ? "0.32rem 0.35rem" : "0.4rem 0.35rem";

  // In search mode the result set REPLACES the handed list — `results` is the
  // answer to the question in the box, and mixing it with the group the box
  // happens to sit in would show rows that do not match. `null` (no answer yet)
  // renders no rows and the "Searching…" line, not the stale group.
  // `results.length === SEARCH_LIMIT` means the server stopped at its ceiling,
  // so the number beside it is a page size, not a total. The header must say
  // which: an account with 371 matching threads was told "200 matches", and the
  // other 171 were exactly the ones the box existed to reach.
  const atCap = (results?.length ?? 0) >= SEARCH_LIMIT;

  const rows = searching ? results ?? [] : threads;

  return (
    <div>
      {onNew && (
        <button
          onClick={handleNew}
          disabled={busy}
          className={cn(
            "flex min-h-9 w-full items-center gap-1.5 rounded-md px-1 border-0 bg-transparent",
            // `truncate`, not wrap: "Nueva en este proyecto" is 22 characters in
            // a 240px column and broke onto a second line, making the row twice
            // as tall as every other row in the list.
            "truncate whitespace-nowrap text-base font-semibold text-accent hover:bg-accent-subtle",
            "focus-ring",
            busy ? "cursor-wait" : "cursor-pointer",
          )}
          style={{
            padding: rowPad,
          }}
        >
          <Plus size={14} strokeWidth={2.5} aria-hidden className="shrink-0" />
          {newLabel}
        </button>
      )}

      {searchable && (
        <div className="relative px-1.5 pb-1.5 pt-0.5">
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              // Escape clears rather than blurring — the box is the only thing
              // standing between the reader and the plain list.
              if (e.key === "Escape") setQuery("");
            }}
            placeholder={t("sidebar.searchPlaceholder")}
            aria-label={t("sidebar.searchAria")}
            // Nothing on this value is escaped, quoted or pattern-ified on the
            // way out: `%`, `_` and `\` are literal text server-side (U2), so
            // "100%" and "snake_case" search for themselves.
            className="w-full min-h-(--tap-target) rounded-md border border-border-control bg-surface px-2.5 pr-9 text-base text-foreground placeholder:text-text-muted focus-visible:border-accent focus-ring"
          />
          {query !== "" && (
            <button
              onClick={() => setQuery("")}
              aria-label={t("sidebar.searchClear")}
              title={t("sidebar.searchClear")}
              className="absolute right-1 top-1/2 flex size-8 -translate-y-1/2 items-center justify-center rounded-md border-0 bg-transparent text-text-muted hover:bg-surface-sunken hover:text-foreground cursor-pointer focus-ring"
            >
              <X size={14} strokeWidth={1.75} aria-hidden />
            </button>
          )}
        </div>
      )}

      {searching && (
        <p
          role="status"
          className={cn(
            "mx-1.5 mb-1.5 text-2xs",
            searchFailed ? "text-(--status-fail)" : "text-text-muted",
          )}
        >
          {searchFailed
            ? t("sidebar.searchFailed")
            : results === null
              ? t("sidebar.searchBusy")
              : results.length === 0
                ? t("sidebar.searchNone", { q: trimmed })
                : results.length === 1
                  ? t("sidebar.searchOne")
                  : atCap
                    ? t("sidebar.searchManyAtCap", { n: results.length })
                    : t("sidebar.searchMany", { n: results.length })}
        </p>
      )}

      {/* The group's own empty state belongs to the group, not to a search that
          found nothing — the search says so itself, above, naming the query. */}
      {!searching && threads.length === 0 && (
        <p
          className="mx-1 my-1.5 text-xs text-text-muted"
        >
          {emptyLabel}
        </p>
      )}

      {rows.map((thread) => {
        const active = thread.id === activeId;
        return (
          <div
            key={thread.id}
            style={{
              display: "flex",
              alignItems: "center",
              gap: "0.25rem",
              borderRadius: "5px",
              background: active ? "var(--col-accent-subtle)" : "transparent",
              borderLeft: active ? "3px solid var(--col-accent)" : "3px solid transparent",
              marginBottom: "1px",
            }}
          >
            {renaming === thread.id ? (
              <input
                autoFocus
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onBlur={() => void commitRename(thread.id)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void commitRename(thread.id);
                  if (e.key === "Escape") setRenaming(null);
                }}
                aria-label={t("sidebar.renameThread")}
                style={{
                  flex: 1,
                  minWidth: 0,
                  font: "inherit",
                  fontSize: "0.78rem",
                  padding: "0.35rem 0.4rem",
                  border: "1px solid var(--col-accent)",
                  borderRadius: "4px",
                  background: "var(--col-surface)",
                  color: "var(--col-text)",
                }}
              />
            ) : (
              <button
                onClick={() => onSelect(thread.id, thread.project_id ?? undefined)}
                onDoubleClick={() => {
                  setRenaming(thread.id);
                  setDraft(thread.title);
                }}
                aria-current={active ? "true" : undefined}
                title={t("sidebar.renameHint", { name: thread.title })}
                style={{
                  flex: 1,
                  minWidth: 0,
                  textAlign: "left",
                  border: "none",
                  background: "transparent",
                  color: active ? "var(--col-accent)" : "var(--col-text-secondary)",
                  fontWeight: active ? 600 : 400,
                  fontSize: dense ? "0.74rem" : "0.78rem",
                  padding: rowPad,
                  cursor: "pointer",
                  // A thread row is the main way into an analysis on a phone,
                  // and it was 27px tall. `min-height`, not a taller padding,
                  // so a wrapped title still grows the row rather than being
                  // clipped by a fixed one.
                  minHeight: "var(--tap-target)",
                  // Column, not row. As a row the timestamp was pinned to the
                  // right and refused to shrink, so in a 240px sidebar it left
                  // the title about 60px — every thread read "What is t…".
                  // Stacked, the title gets the full width and the date sits
                  // under it, which is also what the 44px row height is for.
                  display: "flex",
                  flexDirection: "column",
                  justifyContent: "center",
                  gap: "1px",
                  overflow: "hidden",
                }}
              >
                <span className="w-full truncate">
                  {thread.title || t("sidebar.untitled")}
                </span>
                <span className="w-full truncate text-2xs font-normal text-text-muted">
                  {relativeTime(t, thread.updated_at, locale)}
                </span>
              </button>
            )}
            <button
              onClick={() => onDelete(thread.id, thread.title)}
              aria-label={t("sidebar.deleteAria", { title: thread.title })}
              // Was `title="Borrar"` — a hardcoded Spanish tooltip sitting beside
              // an aria-label that goes through t(), so the two disagreed by
              // locale on the same control.
              title={t("common.delete")}
              className="flex size-11 shrink-0 items-center justify-center rounded-md border-0 bg-transparent text-text-muted hover:bg-surface-sunken hover:text-(--status-fail) cursor-pointer focus-ring"
            >
              {/* Was a 20x23 "x" glyph. */}
              <X size={15} strokeWidth={1.75} aria-hidden />
            </button>
          </div>
        );
      })}
      {confirm && (
        <ConfirmDialog
          options={confirm}
          onConfirm={confirm.onConfirm}
          onCancel={() => setConfirm(null)}
        />
      )}
    </div>
  );
}
