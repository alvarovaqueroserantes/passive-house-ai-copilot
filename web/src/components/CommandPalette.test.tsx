/**
 * Command-palette tests.
 *
 * House style: `fireEvent` and plain vitest matchers, no jest-dom, no
 * user-event — see `ui.test.tsx`.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import { CommandPalette, useCommandShortcut } from "./CommandPalette";

beforeEach(() => {
  // These assertions read SPANISH out of the dictionary, so the locale is
  // pinned — the same thing every other test file here does.
  //
  // It was not pinned at first, and passed anyway, because `detectLocale()`
  // could not detect English: it fell through to DEFAULT_LOCALE ("es") for
  // jsdom's `en-US` navigator. Fixing that defect (2026-09-04) is what turned
  // these two red, which is the defect being visible rather than a regression.
  localStorage.setItem("platform-locale", "es");
});

const SURFACES = [
  { id: "conversation", label: "Conversación" },
  { id: "briefing", label: "Informe" },
  { id: "graph", label: "Vista de grafo", disabled: true },
];

const THREADS = [
  { id: "t1", title: "Airtightness of this building", context: "PHPP_EN_V10.6" },
  { id: "t2", title: "Specific heating demand" },
];

function renderPalette(overrides: Partial<React.ComponentProps<typeof CommandPalette>> = {}) {
  const props = {
    open: true,
    onOpenChange: vi.fn(),
    surfaces: SURFACES,
    onSelectSurface: vi.fn(),
    threads: THREADS,
    onSelectThread: vi.fn(),
    actions: [{ id: "new", label: "Nueva conversación", onSelect: vi.fn() }],
    ...overrides,
  };
  render(
    <I18nProvider>
      <CommandPalette {...props} />
    </I18nProvider>,
  );
  return props;
}

describe("CommandPalette", () => {
  it("renders nothing while closed", () => {
    renderPalette({ open: false });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("is a named dialog, so it is not an unlabelled overlay", () => {
    renderPalette();
    expect(screen.getByRole("dialog", { name: "Buscar y comandos" })).toBeTruthy();
  });

  it("lists surfaces, actions and threads", () => {
    renderPalette();
    expect(screen.getByText("Conversación")).toBeTruthy();
    expect(screen.getByText("Nueva conversación")).toBeTruthy();
    expect(screen.getByText("Airtightness of this building")).toBeTruthy();
  });

  it("shows the project a thread belongs to — two threads can share a title", () => {
    renderPalette();
    expect(screen.getByText("PHPP_EN_V10.6")).toBeTruthy();
  });

  it("reports the chosen surface and closes", () => {
    const p = renderPalette();
    fireEvent.click(screen.getByText("Informe"));
    expect(p.onSelectSurface).toHaveBeenCalledWith("briefing");
    expect(p.onOpenChange).toHaveBeenCalledWith(false);
  });

  it("reports the chosen thread by id", () => {
    const p = renderPalette();
    fireEvent.click(screen.getByText("Specific heating demand"));
    expect(p.onSelectThread).toHaveBeenCalledWith("t2");
  });

  it("does not act on a surface that needs a workbook", () => {
    const p = renderPalette();
    fireEvent.click(screen.getByText("Vista de grafo"));
    expect(p.onSelectSurface).not.toHaveBeenCalled();
  });

  it("says why that surface is unavailable rather than just greying it out", () => {
    renderPalette();
    expect(screen.getByText("necesita un workbook")).toBeTruthy();
  });

  it("renders no thread group when there are none, instead of an empty heading", () => {
    renderPalette({ threads: [] });
    expect(screen.queryByText("CONVERSACIONES")).toBeNull();
    expect(screen.queryByText("Conversaciones")).toBeNull();
  });
});

describe("useCommandShortcut", () => {
  function Probe({ onOpen }: { onOpen: () => void }) {
    useCommandShortcut(onOpen);
    return null;
  }

  it("opens on Ctrl+K and on Meta+K", () => {
    const onOpen = vi.fn();
    render(<Probe onOpen={onOpen} />);
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(onOpen).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(window, { key: "k", metaKey: true });
    expect(onOpen).toHaveBeenCalledTimes(2);
  });

  it("ignores a bare k, so typing a question never opens it", () => {
    const onOpen = vi.fn();
    render(<Probe onOpen={onOpen} />);
    fireEvent.keyDown(window, { key: "k" });
    expect(onOpen).not.toHaveBeenCalled();
  });

  it("leaves richer combinations to the browser", () => {
    const onOpen = vi.fn();
    render(<Probe onOpen={onOpen} />);
    fireEvent.keyDown(window, { key: "k", ctrlKey: true, shiftKey: true });
    fireEvent.keyDown(window, { key: "k", ctrlKey: true, altKey: true });
    expect(onOpen).not.toHaveBeenCalled();
  });

  it("stops listening once unmounted", () => {
    const onOpen = vi.fn();
    const { unmount } = render(<Probe onOpen={onOpen} />);
    unmount();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(onOpen).not.toHaveBeenCalled();
  });
});
