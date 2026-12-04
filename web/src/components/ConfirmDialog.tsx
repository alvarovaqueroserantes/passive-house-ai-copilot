/**
 * ConfirmDialog — accessible replacement for window.confirm (audit finding A14).
 *
 * A native confirm() is jarring, blocks the main thread and styles nothing;
 * a product that deletes threads and projects must ask with its own surface.
 *
 * F6 fixed the one gap the hand-rolled version had. It declared `aria-modal`,
 * moved focus to Cancel and closed on Escape — but it never TRAPPED focus, so
 * Tab walked straight out of a nominally modal dialog into the page behind it,
 * and Shift+Tab landed in the browser chrome. It is built on the Dialog
 * primitive now, which is exactly what that primitive is for: trap, restore on
 * close, `aria-hidden` on the rest of the tree, Escape, and a scroll lock.
 *
 * Three things are deliberately preserved:
 *   - `role="alertdialog"`, not `dialog`. This interrupts to ask about a
 *     destructive action; the two roles are announced differently, and callers'
 *     tests name this one.
 *   - focus lands on **Cancel**, so a reflexive Enter can never confirm a
 *     deletion. Radix would otherwise focus the first tabbable node.
 *   - clicking the backdrop cancels.
 */
"use client";
import { useRef } from "react";
import { Button, Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui";

export interface ConfirmOptions {
  title: string;
  message: string;
  confirmLabel: string;
  cancelLabel?: string;
  tone?: "default" | "danger";
}

export function ConfirmDialog({
  options,
  onConfirm,
  onCancel,
}: {
  options: ConfirmOptions;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const cancelRef = useRef<HTMLButtonElement>(null);
  const danger = options.tone === "danger";

  return (
    <Dialog
      open
      onOpenChange={(next) => {
        // Escape and a backdrop click both arrive here as `false`.
        if (!next) onCancel();
      }}
    >
      <DialogContent
        role="alertdialog"
        hideClose
        // The primitive's own close button is suppressed: this dialog's two
        // buttons ARE the exits, and a third one in the corner is a third
        // answer to a two-answer question.
        aria-label={options.title}
        onOpenAutoFocus={(e) => {
          // Radix focuses the first tabbable element, which is Confirm.
          e.preventDefault();
          cancelRef.current?.focus();
        }}
      >
        <DialogTitle>{options.title}</DialogTitle>
        <DialogDescription className="whitespace-pre-wrap">
          {options.message}
        </DialogDescription>
        <div className="mt-5 flex flex-wrap justify-end gap-2">
          <Button ref={cancelRef} size="sm" variant="secondary" onClick={onCancel}>
            {options.cancelLabel ?? "Cancel"}
          </Button>
          <Button
            size="sm"
            variant="primary"
            className={
              danger
                ? "bg-(--status-fail) hover:bg-(--status-fail) hover:brightness-110"
                : undefined
            }
            onClick={onConfirm}
          >
            {options.confirmLabel}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
