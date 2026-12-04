"use client";
import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/cn";

/**
 * The one badge.
 *
 * Ten independent tone maps existed for this — `STATUS_META`, `LANE_META`,
 * `PALETTE`, `SEVERITY_TONE`, `PRECISION_UI`, `GROUNDING_UI`, `RUN_STATE_TONE`
 * and three more written inline — and no two agreed on the shape of the object
 * (`{fg,bg,border}` vs `{c,bg,b}` vs `{css,label}`) let alone the values. This
 * is that map, once, keyed by what the badge MEANS.
 *
 * The platform rule this must not break: **colour is never the only signal.**
 * A badge always renders its children as text; the `tone` adds a second channel,
 * it does not replace the first (WCAG 1.4.1). `Badge` therefore has no
 * icon-only mode on purpose.
 *
 * The evidence-lane tones intentionally reuse the `--lane-*` tokens and their
 * existing `.lane-*` classes rather than a new palette: those colours are muted
 * and non-semantic by design — they say WHERE a number came from, and must not
 * read as pass/fail.
 */
const badgeVariants = cva(
  [
    "inline-flex items-center gap-1 whitespace-nowrap align-middle",
    "font-medium",
    "[&_svg]:pointer-events-none [&_svg]:shrink-0",
  ].join(" "),
  {
    variants: {
      tone: {
        neutral: "text-text-secondary bg-surface-sunken border-border",
        accent: "text-accent bg-accent-subtle border-accent-border",
        pass: "text-(--status-pass) bg-(--status-pass-bg) border-(--status-pass-border)",
        warn: "text-(--status-warn) bg-(--status-warn-bg) border-(--status-warn-border)",
        fail: "text-(--status-fail) bg-(--status-fail-bg) border-(--status-fail-border)",
        unknown:
          "text-(--status-unknown) bg-(--status-unknown-bg) border-(--status-unknown-border)",
      },
      variant: {
        /** Filled pill with a hairline. The default. */
        solid: "border rounded-full",
        /** No fill — for a dense row where ten filled pills would be noise. */
        quiet: "border-0 bg-transparent rounded-full",
        /** Square-ish, for a value rather than a status. */
        tag: "border rounded-sm",
      },
      size: {
        sm: "px-1.5 py-0.5 text-2xs [&_svg]:size-3",
        md: "px-2 py-0.5 text-xs [&_svg]:size-3.5",
      },
    },
    defaultVariants: { tone: "neutral", variant: "solid", size: "md" },
  },
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

export const Badge = React.forwardRef<HTMLSpanElement, BadgeProps>(function Badge(
  { className, tone, variant, size, ...props },
  ref,
) {
  return (
    <span
      ref={ref}
      className={cn(badgeVariants({ tone, variant, size }), className)}
      {...props}
    />
  );
});

export { badgeVariants };
