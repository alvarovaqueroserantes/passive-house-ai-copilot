"use client";
import * as React from "react";
import * as SwitchPrimitive from "@radix-ui/react-switch";
import { cn } from "@/lib/cn";

/**
 * Form controls.
 *
 * Two things every control here gets that the hand-rolled ones did not:
 *
 *   - `border-border-control`, which is 3.01:1 against its surface in both
 *     themes. The app used one border token for a card edge and a field edge
 *     alike, at 1.24:1 — decorative-fine, WCAG 1.4.11-failing for a control.
 *   - `text-md` (16px) on anything the user types into. Below 16px, iOS Safari
 *     zooms the viewport on focus and does not zoom back out; the composer's
 *     textarea was 14.4px, so every mobile question started with an unwanted
 *     zoom.
 */

const controlBase = [
  "w-full rounded-md bg-surface text-foreground",
  "border border-border-control",
  "placeholder:text-text-muted",
  "transition-[border-color,box-shadow] duration-(--motion-fast) ease-(--ease-out)",
  "focus-ring focus-visible:border-accent",
  "disabled:cursor-not-allowed disabled:opacity-60",
].join(" ");

export const Input = React.forwardRef<
  HTMLInputElement,
  React.InputHTMLAttributes<HTMLInputElement>
>(function Input({ className, ...props }, ref) {
  return (
    <input
      ref={ref}
      className={cn(controlBase, "min-h-(--tap-target) px-3 text-md", className)}
      {...props}
    />
  );
});

export interface TextareaProps
  extends React.TextareaHTMLAttributes<HTMLTextAreaElement> {
  /** Grow with the content up to this many rows, then scroll. */
  autoGrowMaxRows?: number;
}

/**
 * The composer's field, chiefly.
 *
 * `autoGrowMaxRows` replaces the fixed `rows={2}` the composer used: a two-row
 * box with its own scrollbar is the reason the mobile composer read as a
 * cramped slot rather than somewhere to write. Height is set from `scrollHeight`
 * after a reset to `auto`, which is a layout read — done in an effect, after
 * paint, never during render.
 */
export const Textarea = React.forwardRef<HTMLTextAreaElement, TextareaProps>(
  function Textarea({ className, autoGrowMaxRows, onChange, ...props }, ref) {
    const inner = React.useRef<HTMLTextAreaElement | null>(null);
    const setRefs = React.useCallback(
      (node: HTMLTextAreaElement | null) => {
        inner.current = node;
        if (typeof ref === "function") ref(node);
        else if (ref) ref.current = node;
      },
      [ref],
    );

    const resize = React.useCallback(() => {
      const el = inner.current;
      if (!el || !autoGrowMaxRows) return;
      el.style.height = "auto";
      const line = parseFloat(getComputedStyle(el).lineHeight) || 20;
      const max = line * autoGrowMaxRows;
      el.style.height = `${Math.min(el.scrollHeight, max)}px`;
      el.style.overflowY = el.scrollHeight > max ? "auto" : "hidden";
    }, [autoGrowMaxRows]);

    React.useEffect(resize, [resize, props.value]);

    return (
      <textarea
        ref={setRefs}
        onChange={(e) => {
          onChange?.(e);
          resize();
        }}
        className={cn(
          controlBase,
          "px-3 py-2.5 text-md resize-none leading-(--leading-ui)",
          className,
        )}
        {...props}
      />
    );
  },
);

/**
 * A native `<select>`, styled.
 *
 * Native on purpose: on a phone it opens the platform picker, which is a far
 * better control than any listbox we would write, and the caret it draws is the
 * one the platform's users already recognise — so no `appearance-none` and no
 * hand-drawn chevron to keep in sync with two themes.
 *
 * `bg-surface`/`text-foreground` are still set explicitly: Windows renders an
 * unstyled select with its own light chrome. The `color-scheme` declaration
 * added in `globals.css` is what makes the native caret follow the theme.
 */
export const Select = React.forwardRef<
  HTMLSelectElement,
  React.SelectHTMLAttributes<HTMLSelectElement>
>(function Select({ className, ...props }, ref) {
  return (
    <select
      ref={ref}
      className={cn(
        controlBase,
        "min-h-(--tap-target) px-3 text-base cursor-pointer",
        className,
      )}
      {...props}
    />
  );
});

export interface SwitchProps
  extends React.ComponentPropsWithoutRef<typeof SwitchPrimitive.Root> {
  /** Rendered beside the control and used as its accessible name. */
  label: React.ReactNode;
}

/**
 * On/off, with its label as the accessible name.
 *
 * The label is a real `<label htmlFor>` so the text is part of the hit target —
 * `Composer`'s existing plan switch is asserted by name in both locales
 * (`getByRole("switch", { name: "Muéstrame el cambio primero" })`), so the
 * visible text must remain the name. No `aria-label` here for that reason:
 * one would silently override it and break those assertions.
 */
export const Switch = React.forwardRef<
  React.ComponentRef<typeof SwitchPrimitive.Root>,
  SwitchProps
>(function Switch({ className, label, id, ...props }, ref) {
  const auto = React.useId();
  const switchId = id ?? auto;
  return (
    <span className="inline-flex items-center gap-2 min-h-(--tap-target)">
      <SwitchPrimitive.Root
        id={switchId}
        ref={ref}
        className={cn(
          "peer inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full",
          "border border-transparent bg-(--border-control)",
          "transition-colors duration-(--motion-fast) ease-(--ease-out)",
          "data-[state=checked]:bg-accent-solid",
          "focus-ring focus-visible:ring-offset-2 focus-visible:ring-offset-surface",
          "disabled:cursor-not-allowed disabled:opacity-50",
          className,
        )}
        {...props}
      >
        <SwitchPrimitive.Thumb
          className={cn(
            "pointer-events-none block size-4 rounded-full bg-surface shadow-xs",
            "transition-transform duration-(--motion-fast) ease-(--ease-out)",
            "translate-x-0.5 data-[state=checked]:translate-x-4",
          )}
        />
      </SwitchPrimitive.Root>
      <label
        htmlFor={switchId}
        className="cursor-pointer select-none text-base text-text-secondary peer-data-[state=checked]:text-foreground"
      >
        {label}
      </label>
    </span>
  );
});

export const Label = React.forwardRef<
  HTMLLabelElement,
  React.LabelHTMLAttributes<HTMLLabelElement>
>(function Label({ className, ...props }, ref) {
  return (
    <label
      ref={ref}
      className={cn("block text-xs font-medium text-text-secondary", className)}
      {...props}
    />
  );
});
