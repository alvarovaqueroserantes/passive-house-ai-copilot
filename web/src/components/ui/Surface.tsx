"use client";
import * as React from "react";
import * as SeparatorPrimitive from "@radix-ui/react-separator";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/cn";

/**
 * Containers.
 *
 * The measured reason this exists: elevation in the old UI was signalled by
 * nothing at all. Adjacent surfaces differed by 1.05:1 (light) and 1.08:1
 * (dark), the border was 1.24:1, and there were no shadow tokens on cards — so
 * none of the three ways to say "this block sits on top of that one" was in
 * use, and the product read flat. `Card` uses all three at once, by level.
 *
 * The same border-radius-plus-padding formula was reimplemented about seven
 * times (reasoning channel, answer card, plan card, plan step, sweep variant,
 * trajectory section, KPI group). This is that formula, once.
 */
const cardVariants = cva(
  "rounded-lg transition-shadow duration-(--motion-base) ease-(--ease-out)",
  {
    variants: {
      level: {
        /** In the flow of a page. Border only. */
        flat: "bg-surface border border-border",
        /** Lifted off the page: a card in a list, a tool result. */
        raised: "bg-surface-raised border border-border shadow-xs",
        /** Recessed: a code block, a quoted payload, a table header band. */
        sunken: "bg-surface-sunken border border-border-subtle",
        /** Floats over content: popover, menu. Drawer/Dialog set their own. */
        overlay: "bg-surface-overlay border border-border shadow-lg",
      },
      tone: {
        neutral: "",
        accent: "border-accent-border bg-accent-subtle",
        pass: "border-(--status-pass-border) bg-(--status-pass-bg)",
        warn: "border-(--status-warn-border) bg-(--status-warn-bg)",
        fail: "border-(--status-fail-border) bg-(--status-fail-bg)",
      },
      padding: {
        none: "p-0",
        sm: "p-3",
        md: "p-4",
        lg: "p-6",
      },
    },
    defaultVariants: { level: "raised", tone: "neutral", padding: "md" },
  },
);

export interface CardProps
  extends React.HTMLAttributes<HTMLDivElement>,
    VariantProps<typeof cardVariants> {
  asChild?: boolean;
}

export const Card = React.forwardRef<HTMLDivElement, CardProps>(function Card(
  { className, level, tone, padding, ...props },
  ref,
) {
  return (
    <div
      ref={ref}
      className={cn(cardVariants({ level, tone, padding }), className)}
      {...props}
    />
  );
});

export const CardHeader = React.forwardRef<
  HTMLDivElement,
  React.HTMLAttributes<HTMLDivElement>
>(function CardHeader({ className, ...props }, ref) {
  return (
    <div
      ref={ref}
      className={cn("flex items-center justify-between gap-3 mb-3", className)}
      {...props}
    />
  );
});

export const CardTitle = React.forwardRef<
  HTMLHeadingElement,
  React.HTMLAttributes<HTMLHeadingElement> & { as?: "h2" | "h3" | "h4" }
>(function CardTitle({ className, as: Tag = "h3", ...props }, ref) {
  return (
    <Tag
      ref={ref}
      className={cn("m-0 text-base font-semibold text-foreground", className)}
      {...props}
    />
  );
});

/**
 * The small uppercase label above a group.
 *
 * `textTransform: "uppercase"` appeared 24 times across the app with no shared
 * class and no two of them agreeing on size, weight or letter-spacing.
 */
export const Eyebrow = React.forwardRef<
  HTMLParagraphElement,
  React.HTMLAttributes<HTMLParagraphElement>
>(function Eyebrow({ className, ...props }, ref) {
  return (
    <p
      ref={ref}
      className={cn(
        "m-0 text-2xs font-semibold uppercase tracking-wider text-text-muted",
        className,
      )}
      {...props}
    />
  );
});

export const Separator = React.forwardRef<
  React.ComponentRef<typeof SeparatorPrimitive.Root>,
  React.ComponentPropsWithoutRef<typeof SeparatorPrimitive.Root>
>(function Separator({ className, orientation = "horizontal", decorative = true, ...props }, ref) {
  return (
    <SeparatorPrimitive.Root
      ref={ref}
      orientation={orientation}
      decorative={decorative}
      className={cn(
        "shrink-0 bg-border-subtle",
        orientation === "horizontal" ? "h-px w-full" : "h-full w-px",
        className,
      )}
      {...props}
    />
  );
});

export { cardVariants };
