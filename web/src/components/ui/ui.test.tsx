/**
 * Primitive-layer tests.
 *
 * These assert the behaviours the primitives exist to guarantee — the ones a
 * later refactor could quietly drop — not that a class string is spelled a
 * certain way.
 *
 * House style, matched deliberately: `fireEvent` and plain vitest matchers.
 * The existing 692 tests use neither `@testing-library/jest-dom` nor
 * `user-event`, and a primitive layer is not the place to introduce two test
 * dependencies the rest of the suite does not have.
 */
import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { Button, IconButton } from "./Button";
import { Switch, Textarea, Select, Input } from "./Field";
import { Badge } from "./Badge";
import { Segmented } from "./Segmented";
import { TableScroll } from "./Table";
import { Skeleton, EmptyState, Spinner } from "./Feedback";
import { Dialog, DialogContent, DialogTitle } from "./Overlay";

describe("Button", () => {
  it("defaults to type=button, so a button inside the composer's form does not submit it", () => {
    render(<Button>Send</Button>);
    expect(screen.getByRole("button", { name: "Send" }).getAttribute("type")).toBe("button");
  });

  it("lets an explicit type through", () => {
    render(<Button type="submit">Go</Button>);
    expect(screen.getByRole("button", { name: "Go" }).getAttribute("type")).toBe("submit");
  });

  it("asChild renders the caller's element — the download link keeps being a link", () => {
    render(
      <Button asChild>
        <a href="/files/x/download">Save workbook</a>
      </Button>,
    );
    const link = screen.getByRole("link", { name: "Save workbook" });
    expect(link.tagName).toBe("A");
    // A real <a> must not be handed a button's type attribute.
    expect(link.getAttribute("type")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("carries the 44px tap-target floor on every size but xs", () => {
    const { rerender } = render(<Button size="md">A</Button>);
    expect(screen.getByRole("button").className).toContain("min-h-(--tap-target)");
    rerender(<Button size="xs">A</Button>);
    expect(screen.getByRole("button").className).not.toContain("min-h-(--tap-target)");
  });

  it("a caller's utility wins over the variant's own (tailwind-merge, not source order)", () => {
    render(<Button className="rounded-full">A</Button>);
    const cls = screen.getByRole("button").className;
    expect(cls).toContain("rounded-full");
    expect(cls).not.toContain("rounded-md");
  });

  it("does not fire onClick when disabled", () => {
    const onClick = vi.fn();
    render(
      <Button disabled onClick={onClick}>
        A
      </Button>,
    );
    fireEvent.click(screen.getByRole("button"));
    expect(onClick).not.toHaveBeenCalled();
  });

  it("fires onClick when it is not", () => {
    const onClick = vi.fn();
    render(<Button onClick={onClick}>A</Button>);
    fireEvent.click(screen.getByRole("button"));
    expect(onClick).toHaveBeenCalledTimes(1);
  });
});

describe("IconButton", () => {
  it("is named by its aria-label — an icon-only control has no text to name it", () => {
    render(
      <IconButton aria-label="Close inspector">
        <svg />
      </IconButton>,
    );
    expect(screen.getByRole("button", { name: "Close inspector" })).toBeTruthy();
  });
});

describe("Switch", () => {
  // Composer's plan switch is asserted BY ITS VISIBLE TEXT in both locales
  // (getByRole("switch", { name: "Muéstrame el cambio primero" })). An
  // aria-label here would override that name and break those assertions.
  it("takes its accessible name from the visible label, not an aria-label", () => {
    render(
      <Switch label="Muéstrame el cambio primero" checked={false} onCheckedChange={() => {}} />,
    );
    const sw = screen.getByRole("switch", { name: "Muéstrame el cambio primero" });
    expect(sw.getAttribute("aria-label")).toBeNull();
  });

  it("clicking the label toggles it — the text is part of the hit target", () => {
    const onCheckedChange = vi.fn();
    render(<Switch label="Plan mode" checked={false} onCheckedChange={onCheckedChange} />);
    fireEvent.click(screen.getByText("Plan mode"));
    expect(onCheckedChange).toHaveBeenCalledWith(true);
  });

  it("reports its state", () => {
    render(<Switch label="Plan mode" checked onCheckedChange={() => {}} />);
    expect(screen.getByRole("switch").getAttribute("aria-checked")).toBe("true");
  });
});

describe("text entry", () => {
  // Below 16px, iOS Safari zooms the viewport on focus and does not zoom back.
  // The composer's textarea was 14.4px.
  it("Textarea and Input render at the 16px mobile floor", () => {
    render(
      <>
        <Textarea aria-label="Message input" />
        <Input aria-label="Search" />
      </>,
    );
    expect(screen.getByRole("textbox", { name: "Message input" }).className).toContain("text-md");
    expect(screen.getByRole("textbox", { name: "Search" }).className).toContain("text-md");
  });

  it("Textarea forwards changes to the caller", () => {
    const onChange = vi.fn();
    render(<Textarea aria-label="Message input" onChange={onChange} autoGrowMaxRows={8} />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "n50" } });
    expect(onChange).toHaveBeenCalled();
  });

  it("Select stays a native select, so a phone opens the platform picker", () => {
    render(
      <Select aria-label="Reasoning effort" defaultValue="high">
        <option value="high">high</option>
        <option value="low">low</option>
      </Select>,
    );
    expect(screen.getByRole("combobox", { name: "Reasoning effort" }).tagName).toBe("SELECT");
  });
});

describe("Badge", () => {
  // WCAG 1.4.1: the tone is a second channel, never the only one.
  it("always renders its text, so colour is never the only signal", () => {
    render(<Badge tone="fail">Fail</Badge>);
    expect(screen.getByText("Fail").textContent).toBe("Fail");
  });

  it("distinguishes tones by class, on top of the text", () => {
    const { rerender } = render(<Badge tone="pass">Pass</Badge>);
    const pass = screen.getByText("Pass").className;
    rerender(<Badge tone="fail">Fail</Badge>);
    expect(screen.getByText("Fail").className).not.toBe(pass);
  });
});

describe("Segmented", () => {
  const opts = [
    { value: "briefing" as const, label: "Briefing" },
    { value: "conversation" as const, label: "Conversation" },
    { value: "graph" as const, label: "Graph view", disabled: true },
  ];

  // These are surfaces sharing state, not tab panels — and the Playwright suite
  // names them as plain buttons with exact accessible names.
  it("renders plain buttons with the exact names the smoke suite asserts", () => {
    render(
      <Segmented options={opts} value="conversation" onValueChange={() => {}} label="Surface" />,
    );
    expect(screen.getByRole("button", { name: "Briefing" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Conversation" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Graph view" })).toBeTruthy();
    expect(screen.queryByRole("tab")).toBeNull();
  });

  it("marks the selected one with aria-current, and only that one", () => {
    render(
      <Segmented options={opts} value="conversation" onValueChange={() => {}} label="Surface" />,
    );
    expect(
      screen.getByRole("button", { name: "Conversation" }).getAttribute("aria-current"),
    ).toBe("true");
    expect(
      screen.getByRole("button", { name: "Briefing" }).getAttribute("aria-current"),
    ).toBeNull();
  });

  it("reports the chosen value", () => {
    const onValueChange = vi.fn();
    render(
      <Segmented options={opts} value="conversation" onValueChange={onValueChange} label="Surface" />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Briefing" }));
    expect(onValueChange).toHaveBeenCalledWith("briefing");
  });

  it("does not report a disabled option", () => {
    const onValueChange = vi.fn();
    render(
      <Segmented options={opts} value="conversation" onValueChange={onValueChange} label="Surface" />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Graph view" }));
    expect(onValueChange).not.toHaveBeenCalled();
  });
});

describe("TableScroll", () => {
  // The briefing's KPI wrapper used overflow:hidden, which CLIPS the Status and
  // Source columns on a narrow viewport instead of letting them be reached.
  it("scrolls rather than clips, and is reachable by keyboard", () => {
    render(
      <TableScroll label="PHPP KPIs">
        <table>
          <tbody>
            <tr>
              <td>x</td>
            </tr>
          </tbody>
        </table>
      </TableScroll>,
    );
    const region = screen.getByRole("group", { name: "PHPP KPIs" });
    expect(region.className).toContain("overflow-x-auto");
    expect(region.className).not.toContain("overflow-hidden");
    expect(region.getAttribute("tabindex")).toBe("0");
  });
});

describe("Feedback", () => {
  it("Skeleton is hidden from assistive tech — a run of empty boxes is not content", () => {
    const { container } = render(<Skeleton className="h-8" />);
    expect(container.firstElementChild?.getAttribute("aria-hidden")).toBe("true");
  });

  it("Spinner is announced only when it carries a label", () => {
    const { rerender } = render(<Spinner />);
    expect(screen.queryByRole("status")).toBeNull();
    rerender(<Spinner label="Compiling the workbook graph…" />);
    expect(screen.getByRole("status", { name: "Compiling the workbook graph…" })).toBeTruthy();
  });

  it("EmptyState says what to do next, not only that there is nothing", () => {
    render(
      <EmptyState
        title="No KPIs yet"
        description="Compile the workbook to see its own criteria."
        action={<Button>Queue a compile</Button>}
      />,
    );
    expect(screen.getByText("No KPIs yet")).toBeTruthy();
    expect(screen.getByText("Compile the workbook to see its own criteria.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Queue a compile" })).toBeTruthy();
  });
});

describe("Dialog", () => {
  it("keeps role=alertdialog for a destructive confirmation", () => {
    render(
      <Dialog open>
        <DialogContent role="alertdialog" closeLabel="Cancel">
          <DialogTitle>Delete this thread?</DialogTitle>
        </DialogContent>
      </Dialog>,
    );
    expect(screen.getByRole("alertdialog", { name: "Delete this thread?" })).toBeTruthy();
  });

  it("moves focus into the dialog when it opens — ConfirmDialog never trapped it", () => {
    render(
      <Dialog open>
        <DialogContent>
          <DialogTitle>Rename</DialogTitle>
          <Button>Save</Button>
        </DialogContent>
      </Dialog>,
    );
    const dialog = screen.getByRole("dialog");
    expect(dialog.contains(document.activeElement)).toBe(true);
  });

  it("its close control is named, unlike the bare × glyphs it replaces", () => {
    render(
      <Dialog open>
        <DialogContent closeLabel="Close inspector">
          <DialogTitle>Cell</DialogTitle>
        </DialogContent>
      </Dialog>,
    );
    expect(screen.getByRole("button", { name: "Close inspector" })).toBeTruthy();
  });
});
