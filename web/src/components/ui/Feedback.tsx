"use client";
import * as React from "react";
import { cn } from "@/lib/cn";

/**
 * Waiting, emptiness and failure — the three states the app rendered worst.
 *
 * There were four independent spinners at four sizes (8, 10, 16 and 18px), no
 * skeleton anywhere at all, and empty states written as an ad-hoc muted `<p>`
 * per surface. The briefing's own loading state was the bare sentence
 * "Cargando el informe…" held for a graph compile measured at 88 s and capable
 * of exceeding 120 s.
 */

export interface SpinnerProps extends React.HTMLAttributes<HTMLSpanElement> {
  size?: "xs" | "sm" | "md";
  /** Announce to assistive tech. Omit inside a container that already does. */
  label?: string;
}

export function Spinner({ className, size = "sm", label, ...props }: SpinnerProps) {
  const px = size === "xs" ? "size-2.5" : size === "md" ? "size-5" : "size-3.5";
  return (
    <span
      role={label ? "status" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      className={cn(
        px,
        "inline-block shrink-0 rounded-full border-2 border-(--border-control) border-t-accent",
        // The keyframe is defined once in globals.css; prefers-reduced-motion
        // flattens its duration globally, which is the correct behaviour here —
        // the ring stops spinning but still reads as "busy".
        "animate-[spin_0.8s_linear_infinite]",
        className,
      )}
      {...props}
    />
  );
}

/**
 * A placeholder shaped like the thing that is coming.
 *
 * `aria-hidden` on purpose: the skeleton is a visual promise, and a screen
 * reader should hear the container's own `aria-busy`/status text instead of a
 * run of empty boxes.
 */
export function Skeleton({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      aria-hidden
      className={cn(
        "rounded-md bg-surface-sunken animate-pulse motion-reduce:animate-none",
        className,
      )}
      {...props}
    />
  );
}

/** A few rows of skeleton shaped like a table. */
export function SkeletonRows({ rows = 4, className }: { rows?: number; className?: string }) {
  return (
    <div className={cn("flex flex-col gap-2", className)} aria-hidden>
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton
          key={i}
          className="h-8"
          // Ragged widths read as content; identical bars read as a progress bar.
          style={{ width: `${100 - (i % 3) * 12}%` }}
        />
      ))}
    </div>
  );
}

export interface EmptyStateProps {
  /** Decorative — the sentence carries the meaning. */
  icon?: React.ReactNode;
  title: React.ReactNode;
  /** Say what to do next, not just that there is nothing. */
  description?: React.ReactNode;
  action?: React.ReactNode;
  className?: string;
}

export function EmptyState({
  icon,
  title,
  description,
  action,
  className,
}: EmptyStateProps) {
  return (
    <div
      className={cn(
        "flex flex-col items-center justify-center gap-2 px-6 py-10 text-center",
        className,
      )}
    >
      {icon ? (
        <span
          aria-hidden
          className="mb-1 flex size-10 items-center justify-center rounded-full bg-accent-subtle text-accent [&_svg]:size-5"
        >
          {icon}
        </span>
      ) : null}
      <p className="m-0 text-base font-medium text-foreground text-balance">{title}</p>
      {description ? (
        <p className="m-0 max-w-prose text-sm text-text-muted text-pretty">{description}</p>
      ) : null}
      {action ? <div className="mt-2">{action}</div> : null}
    </div>
  );
}
