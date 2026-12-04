/**
 * Ingestion: what starts an upload, what refuses to, and what the reader is
 * told while it runs.
 *
 * The assertions that earn their place are the refusals. A drop overlay that
 * appears for dragged TEXT blanks the whole application for a gesture that
 * cannot possibly deliver a workbook; a paste handler that swallows every
 * paste breaks typing; a second concurrent upload silently repoints the shell
 * at whichever transfer happened to finish last. Each of those is pinned here.
 *
 * House style: `fireEvent` and plain vitest matchers, no jest-dom.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, act } from "@testing-library/react";
import { I18nProvider } from "@/lib/i18n";
import { dragHasFiles, isWorkbook, useIngest } from "@/lib/use-ingest";
import { useWindowFileDrop, useWindowFilePaste, DropOverlay } from "./DropOverlay";
import { WorkbookStatus, formatElapsed } from "./WorkbookStatus";
import type { UploadResult } from "@/lib/types";

const uploadFile = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", () => ({ uploadFile }));

beforeEach(() => {
  localStorage.setItem("platform-locale", "en");
  uploadFile.mockReset();
});
afterEach(() => vi.unstubAllGlobals());

function xlsx(name = "book.xlsx") {
  return new File(["x"], name);
}

/** A `DataTransfer` stand-in: jsdom builds no real one for a synthetic event. */
function transfer(types: string[], files: File[] = []) {
  return { types, files, dropEffect: "" } as unknown as DataTransfer;
}

// ── pure guards ──────────────────────────────────────────────────────────────

describe("guards, before any DOM", () => {
  it("recognises the three extensions the importer accepts, and nothing else", () => {
    expect(isWorkbook(xlsx("a.xlsx"))).toBe(true);
    expect(isWorkbook(xlsx("a.XLSM"))).toBe(true); // case is not a file type
    expect(isWorkbook(xlsx("a.xls"))).toBe(true);
    expect(isWorkbook(xlsx("a.pdf"))).toBe(false);
    expect(isWorkbook(xlsx("xlsx"))).toBe(false); // no dot: not an extension
    expect(isWorkbook(xlsx("book.xlsx.bak"))).toBe(false);
  });

  it("only calls a drag a file drag when the platform says so", () => {
    expect(dragHasFiles(transfer(["Files"]))).toBe(true);
    // Dragging selected text or a link must not blank the application.
    expect(dragHasFiles(transfer(["text/plain"]))).toBe(false);
    expect(dragHasFiles(transfer(["text/uri-list"]))).toBe(false);
    expect(dragHasFiles(null)).toBe(false);
  });

  it("reads a DOMStringList, which is not an array", () => {
    const list = {
      types: { contains: (s: string) => s === "Files" },
    } as unknown as DataTransfer;
    expect(dragHasFiles(list)).toBe(true);
  });

  it("formats the wait as seconds, then m:ss", () => {
    expect(formatElapsed(9)).toBe("9s");
    expect(formatElapsed(59)).toBe("59s");
    expect(formatElapsed(60)).toBe("1:00");
    expect(formatElapsed(95)).toBe("1:35");
  });
});

// ── the machine ──────────────────────────────────────────────────────────────

function Harness({ onUploaded }: { onUploaded?: (r: UploadResult) => void }) {
  const ingest = useIngest(onUploaded ?? (() => {}));
  return (
    <div>
      <button onClick={() => ingest.accept(xlsx())}>go</button>
      <button onClick={() => ingest.accept(xlsx("notes.pdf"))}>bad</button>
      <button onClick={ingest.dismiss}>dismiss</button>
      <output data-testid="phase">{ingest.state.phase}</output>
      <output data-testid="detail">
        {ingest.state.phase === "uploading"
          ? String(ingest.state.pct)   // "null" when the transport cannot say
          : ingest.state.phase === "failed"
          ? ingest.state.reason
          : ""}
      </output>
    </div>
  );
}

function mountHarness(onUploaded?: (r: UploadResult) => void) {
  render(
    <I18nProvider>
      <Harness onUploaded={onUploaded} />
    </I18nProvider>,
  );
  return {
    phase: () => screen.getByTestId("phase").textContent,
    detail: () => screen.getByTestId("detail").textContent,
    start: () => fireEvent.click(screen.getByText("go")),
    startBad: () => fireEvent.click(screen.getByText("bad")),
  };
}

describe("useIngest", () => {
  it("refuses a file the importer cannot read, without touching the network", () => {
    const h = mountHarness();
    h.startBad();
    expect(h.phase()).toBe("failed");
    expect(h.detail()).toContain(".xlsx");
    expect(uploadFile).not.toHaveBeenCalled();
  });

  it("claims no percentage until the transport reports one", () => {
    // `fetch` has no upload-side progress event, so the simple path under the
    // 8 MB threshold genuinely does not know. It used to open at 10% — ten
    // percent of nothing, before a byte had been sent, on the COMMON path.
    // `null` is the honest opening state and the view draws it indeterminate.
    uploadFile.mockImplementation(() => new Promise(() => {}));
    const h = mountHarness();
    h.start();
    expect(h.phase()).toBe("uploading");
    expect(h.detail()).toBe("null");
  });

  it("reports the transfer's real percentage", async () => {
    let report: ((p: number) => void) | undefined;
    uploadFile.mockImplementation((_f: File, onProgress: (p: number) => void) => {
      report = onProgress;
      return new Promise(() => {}); // never settles: we are watching mid-flight
    });
    const h = mountHarness();
    h.start();
    expect(h.phase()).toBe("uploading");
    await act(async () => report!(37));
    expect(h.detail()).toBe("37");
  });

  it("refuses a second workbook while one is in flight", () => {
    uploadFile.mockImplementation(() => new Promise(() => {}));
    const h = mountHarness();
    h.start();
    h.start();
    // Two concurrent transfers would race `onUploaded` and leave the shell
    // pointing at whichever finished last — not necessarily the one dropped last.
    expect(h.detail()).toBe("One workbook at a time. Wait for the current upload to finish.");
    expect(uploadFile).toHaveBeenCalledTimes(1);
  });

  it("hands the result over and returns to idle — the compile is not its business", async () => {
    const result = { file_id: "f1", original_name: "book.xlsx" } as UploadResult;
    uploadFile.mockResolvedValue(result);
    const onUploaded = vi.fn();
    const h = mountHarness(onUploaded);
    await act(async () => {
      h.start();
    });
    expect(onUploaded).toHaveBeenCalledWith(result);
    // NOT "ready": what follows is the graph compile, which the server owns.
    expect(h.phase()).toBe("idle");
  });

  it("keeps the reason a failed upload came with", async () => {
    uploadFile.mockRejectedValue(new Error("Chunked complete failed (507): disk full"));
    const h = mountHarness();
    await act(async () => {
      h.start();
    });
    expect(h.detail()).toBe("Chunked complete failed (507): disk full");
    // …and releases the single-writer slot, so a retry is possible.
    uploadFile.mockImplementation(() => new Promise(() => {}));
    h.start();
    expect(h.phase()).toBe("uploading");
  });

  it("clears a failure on dismiss", async () => {
    uploadFile.mockRejectedValue(new Error("nope"));
    const h = mountHarness();
    await act(async () => {
      h.start();
    });
    fireEvent.click(screen.getByText("dismiss"));
    expect(h.phase()).toBe("idle");
  });
});

// ── window-level surfaces ────────────────────────────────────────────────────

function DropHarness({ onFile }: { onFile: (f: File) => void }) {
  const over = useWindowFileDrop(onFile);
  useWindowFilePaste(onFile);
  return (
    <I18nProvider>
      <output data-testid="over">{String(over)}</output>
      <DropOverlay visible={over} />
    </I18nProvider>
  );
}

/** jsdom's `DragEvent` is not constructible; an Event with the field bolted on is. */
function fireDrag(type: string, dt: DataTransfer) {
  const e = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperty(e, "dataTransfer", { value: dt });
  act(() => {
    window.dispatchEvent(e);
  });
  return e;
}

describe("window drop", () => {
  it("shows the overlay for a file drag and hides it when the drag leaves", () => {
    render(<DropHarness onFile={vi.fn()} />);
    fireDrag("dragenter", transfer(["Files"]));
    expect(screen.getByTestId("over").textContent).toBe("true");
    expect(screen.queryByTestId("drop-overlay")).not.toBeNull();
    fireDrag("dragleave", transfer(["Files"]));
    expect(screen.getByTestId("over").textContent).toBe("false");
  });

  it("survives crossing child elements — the enter/leave pairs are counted", () => {
    render(<DropHarness onFile={vi.fn()} />);
    fireDrag("dragenter", transfer(["Files"])); // window
    fireDrag("dragenter", transfer(["Files"])); // a child under the cursor
    fireDrag("dragleave", transfer(["Files"])); // leaving that child
    // A naive boolean would flicker off here, mid-drag, over the drop target.
    expect(screen.getByTestId("over").textContent).toBe("true");
    fireDrag("dragleave", transfer(["Files"]));
    expect(screen.getByTestId("over").textContent).toBe("false");
  });

  it("ignores a drag of text entirely", () => {
    render(<DropHarness onFile={vi.fn()} />);
    fireDrag("dragenter", transfer(["text/plain"]));
    expect(screen.getByTestId("over").textContent).toBe("false");
    expect(screen.queryByTestId("drop-overlay")).toBeNull();
  });

  it("cancels the browser's own drop, which would navigate away from the app", () => {
    render(<DropHarness onFile={vi.fn()} />);
    const e = fireDrag("dragover", transfer(["Files"]));
    // Without preventDefault here the drop is the browser's: it opens the file
    // and replaces the application, discarding an unsent question.
    expect(e.defaultPrevented).toBe(true);
  });

  it("does not cancel a drag it is not handling", () => {
    render(<DropHarness onFile={vi.fn()} />);
    const e = fireDrag("dragover", transfer(["text/plain"]));
    expect(e.defaultPrevented).toBe(false);
  });

  it("hands over the dropped file and clears the overlay", () => {
    const onFile = vi.fn();
    render(<DropHarness onFile={onFile} />);
    fireDrag("dragenter", transfer(["Files"]));
    const file = xlsx();
    fireDrag("drop", transfer(["Files"], [file]));
    expect(onFile).toHaveBeenCalledWith(file);
    expect(screen.getByTestId("over").textContent).toBe("false");
  });

  it("clears the overlay when the drag ends outside the window", () => {
    render(<DropHarness onFile={vi.fn()} />);
    fireDrag("dragenter", transfer(["Files"]));
    fireDrag("dragend", transfer(["Files"]));
    // Escape, or a drop on another application: no `drop` and, in some engines,
    // no final `dragleave` either — and the overlay would sit over a live app.
    expect(screen.getByTestId("over").textContent).toBe("false");
  });
});

describe("window paste", () => {
  function firePaste(files: File[]) {
    const e = new Event("paste", { bubbles: true, cancelable: true });
    Object.defineProperty(e, "clipboardData", { value: { files } });
    act(() => {
      window.dispatchEvent(e);
    });
    return e;
  }

  it("ingests a pasted workbook", () => {
    const onFile = vi.fn();
    render(<DropHarness onFile={onFile} />);
    const file = xlsx();
    const e = firePaste([file]);
    expect(onFile).toHaveBeenCalledWith(file);
    expect(e.defaultPrevented).toBe(true);
  });

  it("leaves every other paste completely alone", () => {
    const onFile = vi.fn();
    render(<DropHarness onFile={onFile} />);
    // A pasted screenshot, and plain text: neither is a workbook, and both
    // belong to whatever field the reader was typing in.
    const img = firePaste([new File(["x"], "shot.png")]);
    expect(onFile).not.toHaveBeenCalled();
    expect(img.defaultPrevented).toBe(false);
    const text = firePaste([]);
    expect(text.defaultPrevented).toBe(false);
  });
});

// ── the status the reader actually sees ──────────────────────────────────────

describe("WorkbookStatus", () => {
  const file = { fileId: "f1", fileName: "Casa Verde.xlsx" };
  const base = {
    file,
    fileReady: null as boolean | null,
    fileError: null,
    onDismissIngestError: vi.fn(),
  };

  function show(over: Partial<React.ComponentProps<typeof WorkbookStatus>> = {}) {
    render(
      <I18nProvider>
        <WorkbookStatus ingest={{ phase: "idle" }} {...base} {...over} />
      </I18nProvider>,
    );
  }

  it("shows the transfer, by name and by number, before any compile exists", () => {
    show({ ingest: { phase: "uploading", name: "Casa Verde.xlsx", size: 1, pct: 42 } });
    expect(screen.getByText("42%")).toBeTruthy();
    expect(screen.getByLabelText("Uploading Casa Verde.xlsx — 42% done")).toBeTruthy();
  });

  it("keeps the three compile labels the smoke suite reaches by name", () => {
    show({ fileReady: null });
    expect(screen.getByLabelText("File graph compiling")).toBeTruthy();
    cleanupRender();
    show({ fileReady: true });
    expect(screen.getByLabelText("File graph ready")).toBeTruthy();
    cleanupRender();
    show({ fileReady: false });
    expect(screen.getByLabelText("File status unavailable")).toBeTruthy();
  });

  it("names the step the compile is on, rather than spinning at it", () => {
    // A compile runs 88-120s. A looped animation is for 2-10s, so the bare
    // spinner was the wrong control and the server had nothing else to send.
    show({ fileReady: null, stage: "graph" });
    expect(screen.getByText("Compiling the dependency graph")).toBeTruthy();
  });

  it("falls back to the generic wording for a stage it does not know", () => {
    // This client is one deploy behind its backend often enough that a new
    // stage arriving before its translation is the normal case. Printing the
    // server's machine name at a reader is not an option.
    show({ fileReady: null, stage: "resharding" });
    expect(screen.getByText("compiling…")).toBeTruthy();
    expect(screen.queryByText("resharding")).toBeNull();
  });

  it("says the job is queued even when a stage is somehow present", () => {
    // "Queued" is a claim about the LANE — somebody else's workbook is in the
    // one worker — and it outranks any step, because no step is running.
    show({ fileReady: null, queued: true, stage: "graph" });
    expect(screen.getByText("waiting to compile")).toBeTruthy();
    expect(screen.queryByText("Compiling the dependency graph")).toBeNull();
  });

  it("does not call a queued compile a running one", () => {
    // The workbook lane is ONE worker. While somebody else's book is in it,
    // "compiling…" is a progress display for work that is not happening, and
    // the counter beside it reads as this reader's own compile being slow.
    show({ fileReady: null, queued: true });
    expect(screen.getByText("waiting to compile")).toBeTruthy();
    expect(screen.queryByText("compiling…")).toBeNull();
  });

  it("says the workbook's name once it is usable, and nothing else", () => {
    show({ fileReady: true });
    expect(screen.getByText("Casa Verde.xlsx")).toBeTruthy();
  });

  it("prefers the server's own reason to a generic one", () => {
    show({ fileReady: false, fileError: "Import failed: sheet 'Verification' missing" });
    expect(screen.getByText("Import failed: sheet 'Verification' missing")).toBeTruthy();
  });

  it("announces a failed ingest and offers a way to clear it", () => {
    const onDismiss = vi.fn();
    show({
      ingest: { phase: "failed", name: "a.pdf", reason: "Only .xlsx…" },
      onDismissIngestError: onDismiss,
    });
    expect(screen.getByRole("alert")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Dismiss this message" }));
    expect(onDismiss).toHaveBeenCalled();
  });

  it("draws an INDETERMINATE bar, not a zero, when the transport cannot say", () => {
    // ARIA reads a progressbar with no `aria-valuenow` as indeterminate. A `0`
    // would claim nothing has been sent for the whole length of a transfer
    // that is in fact running.
    show({ ingest: { phase: "uploading", name: "Casa Verde.xlsx", size: 1, pct: null } });
    expect(screen.getByLabelText("Uploading Casa Verde.xlsx")).toBeTruthy();
    expect(screen.queryByText("0%")).toBeNull();
    expect(screen.queryByText(/%$/)).toBeNull();
  });

  it("says so plainly when there is no workbook at all", () => {
    show({ file: null });
    expect(screen.getByText("No workbook attached")).toBeTruthy();
  });
});

/** Between two renders inside one test, so `getByLabelText` stays unambiguous. */
function cleanupRender() {
  document.body.innerHTML = "";
}
