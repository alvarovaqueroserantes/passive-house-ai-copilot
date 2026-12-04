"use client";
import * as React from "react";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/cn";

/**
 * The one button.
 *
 * Before this file the app had no button component at all: every one was a bare
 * `<button style={{…}}>` with its own padding, radius and font size, and the
 * five toggle-shaped controls (sidebar nav, plan switch, theme, locale, graph
 * mode) were five independent implementations of "active vs inactive".
 *
 * Three rules are baked in rather than left to call sites:
 *   - `min-h-(--tap-target)` on every size except `xs`, so a control is at least
 *     44px tall. 54 controls measured below that on one 390px screen.
 *   - a real `hover:` state in CSS. The app's hover effects were all inline
 *     `e.currentTarget.style` mutations on `onMouseEnter`, which by construction
 *     never fire for a keyboard user; two of them had no `onFocus` counterpart
 *     at all, so the affordance simply did not exist without a mouse.
 *   - `focus-visible:ring-2` on the accent, which is 4.90:1 against the light
 *     surface and 7.38:1 against the dark one.
 *
 * `asChild` renders the caller's element with these classes instead of a
 * `<button>` — the way to give a real `<a href>` the same shape without the
 * "button that is secretly a link" problem (`SaveWorkbook`'s download needs it).
 */
const buttonVariants = cva(
  [
    "inline-flex items-center justify-center gap-2 whitespace-nowrap",
    "rounded-md font-medium",
    "transition-[background-color,border-color,color,box-shadow] duration-(--motion-fast) ease-(--ease-out)",
    "focus-ring focus-visible:ring-offset-2 focus-visible:ring-offset-surface",
    "disabled:pointer-events-none disabled:opacity-50",
    "[&_svg]:pointer-events-none [&_svg]:shrink-0",
  ].join(" "),
  {
    variants: {
      variant: {
        /** The one action a surface is actually for. At most one per view. */
        primary:
          "bg-accent-solid text-on-accent hover:bg-(--accent-solid-hover) active:bg-(--accent-active) shadow-xs",
        /** Everything else that is still an action. */
        secondary:
          "bg-surface text-foreground border border-border-control hover:bg-surface-sunken active:bg-surface-sunken",
        /** Sits inside dense chrome — toolbars, rows, card headers. */
        ghost:
          "bg-transparent text-text-secondary hover:bg-surface-sunken hover:text-foreground",
        /** Reads as a link, behaves as a button. */
        link: "bg-transparent text-accent underline underline-offset-4 hover:text-(--accent-hover)",
        /** Deletes something. Confirmation is the caller's job, not the colour's. */
        danger:
          "bg-transparent text-(--status-fail) border border-(--status-fail-border) hover:bg-(--status-fail-bg)",
      },
      size: {
        /** Only for controls inside a text run, where 44px would break the line. */
        xs: "h-6 px-2 text-2xs gap-1 [&_svg]:size-3",
        sm: "min-h-(--tap-target) px-3 text-xs [&_svg]:size-4",
        md: "min-h-(--tap-target) px-4 text-base [&_svg]:size-4",
        lg: "min-h-12 px-5 text-md [&_svg]:size-5",
      },
      /** Fills its container — the mobile composer's send button, chiefly. */
      block: { true: "w-full", false: "" },
    },
    defaultVariants: { variant: "secondary", size: "md", block: false },
  },
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean;
}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  function Button({ className, variant, size, block, asChild, type, ...props }, ref) {
    const Comp = asChild ? Slot : "button";
    return (
      <Comp
        ref={ref}
        // A <button> inside a <form> defaults to type="submit". Every button in
        // this app is an action, not a submit, and the composer IS inside a form.
        type={asChild ? undefined : (type ?? "button")}
        className={cn(buttonVariants({ variant, size, block }), className)}
        {...props}
      />
    );
  },
);

export interface IconButtonProps extends Omit<ButtonProps, "block"> {
  /** Required: an icon-only control has no visible text to name it. */
  "aria-label": string;
}

/**
 * A square button whose only child is an icon.
 *
 * The `aria-label` is a required prop, not a convention — the app's close
 * buttons were `×` glyphs at 17×23px, and an unlabelled one is unusable with a
 * screen reader and unhittable with a thumb. Both are fixed here by type.
 */
export const IconButton = React.forwardRef<HTMLButtonElement, IconButtonProps>(
  function IconButton({ className, size = "md", variant = "ghost", ...props }, ref) {
    return (
      <Button
        ref={ref}
        variant={variant}
        size={size}
        className={cn(
          "aspect-square p-0",
          size === "xs" ? "w-6" : size === "sm" ? "w-11" : size === "lg" ? "w-12" : "w-11",
          className,
        )}
        {...props}
      />
    );
  },
);

export { buttonVariants };
