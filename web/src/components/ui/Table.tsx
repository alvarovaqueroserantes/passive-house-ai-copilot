"use client";
import * as React from "react";
import { cn } from "@/lib/cn";

/**
 * One posture for "a table", because the app currently has three.
 *
 * Measured: five tables wrap themselves in `overflowX: "auto"`, three have no
 * wrapper at all, and the briefing's six-column KPI table wraps itself in
 * `overflow: "hidden"` — which does not scroll, it **clips**, so on a narrow
 * viewport the Status and Source columns simply cease to exist. Of the three
 * behaviours that is the only one that loses information.
 *
 * `TableScroll` is therefore not optional decoration; it is how a dense
 * engineering table stays reachable on a phone without the page itself
 * scrolling sideways. It is also focusable, because a region that scrolls must
 * be reachable by keyboard (WCAG 2.1.1).
 */
export const TableScroll = React.forwardRef<
  HTMLDivElement,
  React.HTMLAttributes<HTMLDivElement> & { label?: string }
>(function TableScroll({ className, label, children, ...props }, ref) {
  return (
    <div
      ref={ref}
      // Keyboard users need to reach a scroll container; `tabIndex={0}` plus a
      // group role is the pattern that does not also announce a bogus widget.
      tabIndex={0}
      role="group"
      aria-label={label}
      className={cn(
        "w-full overflow-x-auto overscroll-x-contain rounded-md",
        "focus-ring",
        className,
      )}
      {...props}
    >
      {children}
    </div>
  );
});

export const Table = React.forwardRef<
  HTMLTableElement,
  React.TableHTMLAttributes<HTMLTableElement>
>(function Table({ className, ...props }, ref) {
  return (
    <table
      ref={ref}
      className={cn(
        "w-full border-collapse text-sm tabular",
        // Numbers that do not share a column width are numbers that cannot be
        // compared at a glance, which is most of what this product renders.
        className,
      )}
      {...props}
    />
  );
});

export const THead = React.forwardRef<
  HTMLTableSectionElement,
  React.HTMLAttributes<HTMLTableSectionElement>
>(function THead({ className, ...props }, ref) {
  return <thead ref={ref} className={cn("bg-surface-sunken", className)} {...props} />;
});

export const TBody = React.forwardRef<
  HTMLTableSectionElement,
  React.HTMLAttributes<HTMLTableSectionElement>
>(function TBody({ className, ...props }, ref) {
  return <tbody ref={ref} className={className} {...props} />;
});

export const TR = React.forwardRef<
  HTMLTableRowElement,
  React.HTMLAttributes<HTMLTableRowElement>
>(function TR({ className, ...props }, ref) {
  return (
    <tr
      ref={ref}
      className={cn("border-b border-border-subtle last:border-0", className)}
      {...props}
    />
  );
});

export const TH = React.forwardRef<
  HTMLTableCellElement,
  React.ThHTMLAttributes<HTMLTableCellElement>
>(function TH({ className, scope = "col", ...props }, ref) {
  return (
    <th
      ref={ref}
      scope={scope}
      className={cn(
        "whitespace-nowrap px-3 py-2 text-left align-bottom",
        "text-2xs font-semibold uppercase tracking-wide text-text-muted",
        className,
      )}
      {...props}
    />
  );
});

export const TD = React.forwardRef<
  HTMLTableCellElement,
  React.TdHTMLAttributes<HTMLTableCellElement> & { numeric?: boolean }
>(function TD({ className, numeric, ...props }, ref) {
  return (
    <td
      ref={ref}
      className={cn(
        "px-3 py-2 align-top text-foreground",
        numeric && "text-right",
        className,
      )}
      {...props}
    />
  );
});
