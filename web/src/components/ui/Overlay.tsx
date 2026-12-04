"use client";
import * as React from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import * as TooltipPrimitive from "@radix-ui/react-tooltip";
import { X } from "lucide-react";
import { cn } from "@/lib/cn";
import { IconButton } from "./Button";

/**
 * Things that float over the page.
 *
 * Built on Radix rather than by hand for one measured reason: the app's own
 * `ConfirmDialog` sets `role="alertdialog"` and `aria-modal="true"` and moves
 * focus to Cancel, but never traps it — Tab walks straight out of a nominally
 * modal dialog into the page behind it. Focus trapping, restore-on-close,
 * `aria-hidden` on the rest of the tree and Escape handling are exactly what
 * this primitive is for, and writing them again by hand is how that bug happens
 * a second time.
 *
 * `ConfirmDialog` keeps its own `role="alertdialog"` when it migrates: an
 * alertdialog is not a dialog, and its Playwright/RTL assertions name that role.
 */

export const Dialog = DialogPrimitive.Root;
export const DialogTrigger = DialogPrimitive.Trigger;
export const DialogClose = DialogPrimitive.Close;

const Overlay = React.forwardRef<
  React.ComponentRef<typeof DialogPrimitive.Overlay>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Overlay>
>(function Overlay({ className, ...props }, ref) {
  return (
    <DialogPrimitive.Overlay
      ref={ref}
      className={cn(
        "fixed inset-0 z-(--z-overlay) bg-(--scrim)",
        "data-[state=open]:animate-in data-[state=open]:fade-in-0",
        "data-[state=closed]:animate-out data-[state=closed]:fade-out-0",
        className,
      )}
      {...props}
    />
  );
});

export interface DialogContentProps
  extends React.ComponentPropsWithoutRef<typeof DialogPrimitive.Content> {
  /** `alertdialog` for a destructive confirmation; `dialog` otherwise. */
  role?: "dialog" | "alertdialog";
  hideClose?: boolean;
  closeLabel?: string;
}

export const DialogContent = React.forwardRef<
  React.ComponentRef<typeof DialogPrimitive.Content>,
  DialogContentProps
>(function DialogContent(
  { className, children, role = "dialog", hideClose, closeLabel = "Close", ...props },
  ref,
) {
  return (
    <DialogPrimitive.Portal>
      <Overlay />
      <DialogPrimitive.Content
        ref={ref}
        role={role}
        className={cn(
          "fixed left-1/2 top-1/2 z-(--z-modal) -translate-x-1/2 -translate-y-1/2",
          "w-[calc(100vw-2rem)] max-w-md",
          "rounded-xl border border-border bg-surface-overlay p-6 shadow-lg",
          "data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95",
          "data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-95",
          className,
        )}
        {...props}
      >
        {children}
        {hideClose ? null : (
          <DialogPrimitive.Close asChild>
            <IconButton
              aria-label={closeLabel}
              size="sm"
              className="absolute right-3 top-3"
            >
              <X aria-hidden />
            </IconButton>
          </DialogPrimitive.Close>
        )}
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  );
});

export const DialogTitle = React.forwardRef<
  React.ComponentRef<typeof DialogPrimitive.Title>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Title>
>(function DialogTitle({ className, ...props }, ref) {
  return (
    <DialogPrimitive.Title
      ref={ref}
      className={cn("m-0 mb-2 text-lg font-semibold text-foreground text-balance", className)}
      {...props}
    />
  );
});

export const DialogDescription = React.forwardRef<
  React.ComponentRef<typeof DialogPrimitive.Description>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Description>
>(function DialogDescription({ className, ...props }, ref) {
  return (
    <DialogPrimitive.Description
      ref={ref}
      className={cn("m-0 text-base text-text-secondary text-pretty", className)}
      {...props}
    />
  );
});

export interface DrawerContentProps extends DialogContentProps {
  side?: "left" | "right" | "bottom";
}

/**
 * A panel anchored to an edge.
 *
 * `side="bottom"` is the mobile answer to a right-hand drawer: a 360px panel on
 * a 390px viewport leaves the primary surface a sliver, so the cell inspector
 * becomes a sheet instead. `overscroll-contain` stops the sheet's own scroll
 * from chaining to the page behind it, and the bottom sheet pads itself with
 * the safe-area inset.
 */
export const DrawerContent = React.forwardRef<
  React.ComponentRef<typeof DialogPrimitive.Content>,
  DrawerContentProps
>(function DrawerContent(
  { className, children, side = "right", hideClose, closeLabel = "Close", ...props },
  ref,
) {
  return (
    <DialogPrimitive.Portal>
      <Overlay />
      <DialogPrimitive.Content
        ref={ref}
        className={cn(
          "fixed z-(--z-drawer) flex flex-col overscroll-contain bg-surface shadow-lg",
          "transition ease-(--ease-out)",
          side === "right" &&
            "inset-y-0 right-0 w-full max-w-[26rem] border-l border-border data-[state=open]:animate-in data-[state=open]:slide-in-from-right data-[state=closed]:animate-out data-[state=closed]:slide-out-to-right",
          side === "left" &&
            "inset-y-0 left-0 w-[82vw] max-w-80 border-r border-border data-[state=open]:animate-in data-[state=open]:slide-in-from-left data-[state=closed]:animate-out data-[state=closed]:slide-out-to-left",
          side === "bottom" &&
            "inset-x-0 bottom-0 max-h-[85dvh] rounded-t-xl border-t border-border pb-[env(safe-area-inset-bottom)] data-[state=open]:animate-in data-[state=open]:slide-in-from-bottom data-[state=closed]:animate-out data-[state=closed]:slide-out-to-bottom",
          className,
        )}
        {...props}
      >
        {children}
        {hideClose ? null : (
          <DialogPrimitive.Close asChild>
            <IconButton aria-label={closeLabel} size="sm" className="absolute right-3 top-3">
              <X aria-hidden />
            </IconButton>
          </DialogPrimitive.Close>
        )}
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  );
});

/**
 * Tooltips.
 *
 * A tooltip is never the only place a fact lives — it does not exist on touch
 * and it is skipped by several screen-reader modes. The app currently leans on
 * native `title=`, and several of those disagree with the `aria-label` on the
 * very same element (one in English, its label through `t()`); this primitive is
 * where that gets fixed, by giving the explanation one home.
 */
export const TooltipProvider = TooltipPrimitive.Provider;

export function Tooltip({
  content,
  children,
  side = "top",
  ...props
}: {
  content: React.ReactNode;
  children: React.ReactNode;
  side?: "top" | "right" | "bottom" | "left";
} & Omit<React.ComponentPropsWithoutRef<typeof TooltipPrimitive.Root>, "children">) {
  return (
    <TooltipPrimitive.Root {...props}>
      <TooltipPrimitive.Trigger asChild>{children}</TooltipPrimitive.Trigger>
      <TooltipPrimitive.Portal>
        <TooltipPrimitive.Content
          side={side}
          sideOffset={6}
          className={cn(
            "z-(--z-overlay) max-w-64 rounded-md border border-border bg-surface-overlay",
            "px-2.5 py-1.5 text-xs text-foreground shadow-md",
            "data-[state=delayed-open]:animate-in data-[state=delayed-open]:fade-in-0",
          )}
        >
          {content}
        </TooltipPrimitive.Content>
      </TooltipPrimitive.Portal>
    </TooltipPrimitive.Root>
  );
}
