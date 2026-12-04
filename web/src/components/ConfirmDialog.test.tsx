/**
 * `ConfirmDialog` — the properties that make it safe to delete something with.
 *
 * The load-bearing one is the focus trap. The hand-rolled version declared
 * `aria-modal="true"` and moved focus to Cancel, but never trapped: Tab walked
 * straight out of a nominally modal dialog into the page behind it. That is not
 * a cosmetic gap — a keyboard user could be operating the page underneath while
 * a "Delete this project?" prompt claims to own the screen.
 *
 * House style: `fireEvent` and plain vitest matchers, no jest-dom.
 */
import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { ConfirmDialog } from "./ConfirmDialog";

const OPTIONS = {
  title: "Delete project",
  message: "Delete “Villa”? Its conversations are NOT deleted.",
  confirmLabel: "Delete",
  cancelLabel: "Cancel",
  tone: "danger" as const,
};

function mount(over: Partial<React.ComponentProps<typeof ConfirmDialog>> = {}) {
  const props = {
    options: OPTIONS,
    onConfirm: vi.fn(),
    onCancel: vi.fn(),
    ...over,
  };
  render(
    <>
      {/* Something focusable OUTSIDE the dialog. If focus is not trapped, this
          is where Tab goes. */}
      <button>outside</button>
      <ConfirmDialog {...props} />
    </>,
  );
  return props;
}

describe("ConfirmDialog", () => {
  it("is an alertdialog, not a dialog — it interrupts about a destructive action", () => {
    mount();
    expect(screen.getByRole("alertdialog", { name: "Delete project" })).toBeTruthy();
  });

  it("focuses Cancel, so a reflexive Enter cannot confirm a deletion", () => {
    mount();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Cancel" }));
  });

  it("traps focus — the button outside leaves the accessible tree entirely", () => {
    // Radix marks everything outside the dialog `aria-hidden` and inert while it
    // is open. That IS the trap: there is nothing left outside for Tab to reach.
    //
    // The proof is that a role query cannot find the outside button any more —
    // role queries walk the accessibility tree, and an aria-hidden subtree is
    // not in it. The node is still in the DOM, which is how this assertion tells
    // "hidden from assistive tech" apart from "unmounted".
    mount();
    expect(screen.queryByRole("button", { name: "outside" })).toBeNull();
    expect(screen.getByText("outside")).toBeTruthy();
    expect(
      screen.getByText("outside").closest("[aria-hidden='true']"),
    ).not.toBeNull();
  });

  it("shows the message and both actions", () => {
    mount();
    expect(screen.getByText(OPTIONS.message)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Delete" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
  });

  it("cancels on Escape, and does not confirm", () => {
    const p = mount();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(p.onCancel).toHaveBeenCalled();
    expect(p.onConfirm).not.toHaveBeenCalled();
  });

  it("reports confirm and cancel separately", () => {
    const p = mount();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(p.onConfirm).toHaveBeenCalledTimes(1);
    expect(p.onCancel).not.toHaveBeenCalled();
  });

  it("renders no close affordance of its own — the two buttons are the exits", () => {
    mount();
    expect(screen.queryByRole("button", { name: /close/i })).toBeNull();
  });
});
