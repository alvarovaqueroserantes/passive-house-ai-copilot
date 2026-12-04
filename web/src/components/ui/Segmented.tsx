"use client";
import * as React from "react";
import { cn } from "@/lib/cn";

/**
 * The one "pick one of these" control.
 *
 * Five separate implementations of an active/inactive pair existed: the surface
 * nav, the graph-view mode switch, the theme cycle, the locale toggle and the
 * plan switch. Three of them are genuinely this control.
 *
 * Deliberately NOT Radix Tabs. The surfaces are not tab panels — they share
 * state, only one of them stays mounted, and their Playwright assertions name
 * them as plain buttons with exact accessible names (`Briefing`, `Conversation`,
 * `Graph view`). Rendering them as `role="tab"` would change those names' roles
 * and break the suite for no accessibility gain, since the panels are not
 * siblings of the list. So: real buttons, with `aria-current` carrying the
 * selection the way a navigation does.
 */
export interface SegmentedOption<T extends string> {
  value: T;
  label: React.ReactNode;
  icon?: React.ReactNode;
  disabled?: boolean;
}

export interface SegmentedProps<T extends string> {
  options: SegmentedOption<T>[];
  value: T;
  onValueChange: (value: T) => void;
  /** Names the group for assistive tech. */
  label: string;
  orientation?: "horizontal" | "vertical";
  className?: string;
}

export function Segmented<T extends string>({
  options,
  value,
  onValueChange,
  label,
  orientation = "horizontal",
  className,
}: SegmentedProps<T>) {
  return (
    <div
      role="group"
      aria-label={label}
      className={cn(
        "flex gap-1 rounded-lg bg-surface-sunken p-1",
        orientation === "vertical" ? "flex-col" : "flex-row",
        className,
      )}
    >
      {options.map((opt) => {
        const selected = opt.value === value;
        return (
          <button
            key={opt.value}
            type="button"
            // `aria-current`, not `aria-selected`: these are not tabs. A screen
            // reader announces "current page"-style selection without implying a
            // tablist that does not exist.
            aria-current={selected ? "true" : undefined}
            disabled={opt.disabled}
            onClick={() => onValueChange(opt.value)}
            className={cn(
              "inline-flex min-h-(--tap-target) flex-1 items-center justify-center gap-2 rounded-md px-3",
              "text-base font-medium whitespace-nowrap",
              "transition-[background-color,color,box-shadow] duration-(--motion-fast) ease-(--ease-out)",
              "focus-ring",
              "disabled:pointer-events-none disabled:opacity-45",
              "[&_svg]:size-4 [&_svg]:shrink-0 [&_svg]:pointer-events-none",
              selected
                ? "bg-surface text-foreground shadow-xs"
                : "bg-transparent text-text-secondary hover:text-foreground hover:bg-surface/60",
            )}
          >
            {opt.icon}
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}
