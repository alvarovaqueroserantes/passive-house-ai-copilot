"use client";
import * as React from "react";
import { Command } from "cmdk";
import { Search } from "lucide-react";
import { cn } from "@/lib/cn";
import { useI18n } from "@/lib/i18n";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui";

/**
 * Command palette.
 *
 * The one interaction this redesign adds, and it earns its place from the shape
 * of the data: a project holds many threads, the sidebar lists them in a
 * scrolling column, and reaching an older one means opening a drawer (on a
 * phone), expanding a project, and scrolling. Typing three letters is better.
 *
 * It is presentational on purpose — it loads nothing. `ProjectSidebar` is the
 * single loader of projects and conversations, so the palette is handed the
 * rows that sidebar already fetched rather than fetching a second copy that
 * could disagree with the one on screen.
 */

export interface PaletteSurface {
  id: string;
  label: string;
  icon?: React.ReactNode;
  disabled?: boolean;
}

export interface PaletteThread {
  id: string;
  title: string;
  /** The project it belongs to, when it belongs to one. */
  context?: string;
}

export interface PaletteAction {
  id: string;
  label: string;
  icon?: React.ReactNode;
  onSelect: () => void;
}

export interface CommandPaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  surfaces: PaletteSurface[];
  onSelectSurface: (id: string) => void;
  threads: PaletteThread[];
  onSelectThread: (id: string) => void;
  actions: PaletteAction[];
}

/**
 * Registers the shortcut and reports it.
 *
 * Exported so the trigger in the top bar can share the same key vocabulary
 * rather than printing a hint that some other code is responsible for honouring.
 */
export function useCommandShortcut(onOpen: () => void) {
  React.useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() !== "k") return;
      if (!e.metaKey && !e.ctrlKey) return;
      // Never steal the shortcut from a browser's own find-in-page etc.; ⌘K is
      // unclaimed, but a modifier soup like ⌘⇧K is not ours.
      if (e.altKey || e.shiftKey) return;
      e.preventDefault();
      onOpen();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onOpen]);
}

const itemClass = cn(
  "flex min-h-10 cursor-pointer items-center gap-2.5 rounded-md px-2.5 text-base",
  "text-text-secondary",
  // cmdk marks the active row with data-selected; it is driven by both the
  // keyboard and the pointer, so one rule covers hover and arrow-key alike.
  "data-[selected=true]:bg-accent-subtle data-[selected=true]:text-foreground",
  "data-[disabled=true]:pointer-events-none data-[disabled=true]:opacity-45",
  "[&_svg]:size-4 [&_svg]:shrink-0 [&_svg]:text-text-muted",
  "data-[selected=true]:[&_svg]:text-accent",
);

const groupClass = cn(
  "[&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:pt-3",
  "[&_[cmdk-group-heading]]:text-2xs [&_[cmdk-group-heading]]:font-semibold",
  "[&_[cmdk-group-heading]]:uppercase [&_[cmdk-group-heading]]:tracking-wider",
  "[&_[cmdk-group-heading]]:text-text-muted",
);

export function CommandPalette({
  open,
  onOpenChange,
  surfaces,
  onSelectSurface,
  threads,
  onSelectThread,
  actions,
}: CommandPaletteProps) {
  const { t } = useI18n();
  const [query, setQuery] = React.useState("");

  // A palette that reopens holding the last search is a palette that shows the
  // wrong thing on the first frame.
  React.useEffect(() => {
    if (!open) setQuery("");
  }, [open]);

  const run = (fn: () => void) => {
    onOpenChange(false);
    fn();
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="top-[12vh] max-w-lg translate-y-0 p-0"
        closeLabel={t("cmd.close")}
        hideClose
        aria-label={t("cmd.open")}
      >
        {/* Radix requires a title for the accessible name; it is the palette's
            purpose, not a visible heading, so it is visually hidden rather than
            omitted (omitting it logs a Radix a11y error and leaves the dialog
            unnamed). */}
        <DialogTitle className="sr-only">{t("cmd.open")}</DialogTitle>
        <Command
          // Filtering is cmdk's own; it scores on the rendered value, so each
          // Item carries a `value` that includes its context (project name) —
          // otherwise two threads titled "Heating demand" are indistinguishable.
          label={t("cmd.open")}
          className="w-full"
        >
          <div className="flex items-center gap-2 border-b border-border px-3">
            <Search size={16} strokeWidth={1.5} aria-hidden className="shrink-0 text-text-muted" />
            <Command.Input
              value={query}
              onValueChange={setQuery}
              placeholder={t("cmd.placeholder")}
              className={cn(
                "h-12 w-full border-0 bg-transparent text-md text-foreground",
                // The dialog itself is the focus context and the row highlight
                // already shows where the keyboard is; the global :focus-visible
                // ring would draw a second box around a borderless field.
                "placeholder:text-text-muted outline-none focus-visible:outline-none",
              )}
            />
          </div>

          {/* cmdk labels its listbox `aria-label="Suggestions"` — a hardcoded
              English string reaching a screen reader on a product whose default
              locale is Spanish. Found by the Spanish Playwright projection,
              which is the first thing in this repository ever to run that path.
              The prop is `label`, NOT `aria-label`: cmdk writes the attribute
              itself from `label`, so an `aria-label` passed here is overwritten
              and silently ignored — verified in the browser before this line. */}
          <Command.List
            label={t("cmd.results")}
            className="max-h-[min(24rem,60dvh)] overflow-y-auto overscroll-contain p-2"
          >
            <Command.Empty className="px-2.5 py-6 text-center text-base text-text-muted">
              {t("cmd.empty")}
            </Command.Empty>

            {surfaces.length > 0 && (
              <Command.Group heading={t("cmd.groupSurfaces")} className={groupClass}>
                {surfaces.map((s) => (
                  <Command.Item
                    key={s.id}
                    value={`surface ${s.label}`}
                    disabled={s.disabled}
                    onSelect={() => run(() => onSelectSurface(s.id))}
                    className={itemClass}
                  >
                    {s.icon}
                    <span className="flex-1 truncate">{s.label}</span>
                    {s.disabled && (
                      <span className="shrink-0 text-2xs text-text-muted">
                        {t("cmd.needsWorkbook")}
                      </span>
                    )}
                  </Command.Item>
                ))}
              </Command.Group>
            )}

            {actions.length > 0 && (
              <Command.Group heading={t("cmd.groupActions")} className={groupClass}>
                {actions.map((a) => (
                  <Command.Item
                    key={a.id}
                    value={`action ${a.label}`}
                    onSelect={() => run(a.onSelect)}
                    className={itemClass}
                  >
                    {a.icon}
                    <span className="flex-1 truncate">{a.label}</span>
                  </Command.Item>
                ))}
              </Command.Group>
            )}

            {threads.length > 0 && (
              <Command.Group heading={t("cmd.groupThreads")} className={groupClass}>
                {threads.map((th) => (
                  <Command.Item
                    key={th.id}
                    value={`thread ${th.title} ${th.context ?? ""}`}
                    onSelect={() => run(() => onSelectThread(th.id))}
                    className={itemClass}
                  >
                    <span className="flex-1 truncate">{th.title}</span>
                    {th.context && (
                      <span className="max-w-40 shrink-0 truncate text-2xs text-text-muted">
                        {th.context}
                      </span>
                    )}
                  </Command.Item>
                ))}
              </Command.Group>
            )}
          </Command.List>
        </Command>
      </DialogContent>
    </Dialog>
  );
}
