import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { I18nProvider, translate } from "@/lib/i18n";
import type { KnowledgeSaveIntent } from "@/lib/types";
import type { AskOptions } from "@/lib/api";
import { KnowledgeSavePanel } from "./KnowledgeSavePanel";
import { Conversation } from "../Conversation";

const api = vi.hoisted(() => ({
  getKnowledgeSaveIntents: vi.fn(),
  confirmKnowledgeSave: vi.fn(),
  cancelKnowledgeSave: vi.fn(),
  ask: vi.fn(),
  startAgentJob: undefined,
  listJobs: undefined,
  getJob: undefined,
  requestJobCancel: undefined,
  findConversationId: vi.fn(),
  getConversation: vi.fn(),
}));
vi.mock("@/lib/api", () => api);

function intent(over: Partial<KnowledgeSaveIntent> = {}): KnowledgeSaveIntent {
  return {
    intent_id: "intent-one", intent_version: "version-one", observation_id: "observed-one",
    state: "pending", scope: "owner", project_id: null,
    url: "https://example.com/observed", title: "Observed source",
    text: "Exactly the fetched text. <script>alert('untrusted')</script>",
    content_hash: "hash-one", retrieved_at: "2026-09-19T10:00:00Z",
    source_type: "web", terms_status: "unknown", expires_at: 9_999_999_999,
    truncated: false, receipt: null, ...over,
  };
}

function confirmed(over: Partial<KnowledgeSaveIntent> = {}): KnowledgeSaveIntent {
  return intent({ state: "confirmed", receipt: {
    source_id: "source-one", chunk_id: "chunk-one", status: "candidate", scope: "owner",
    content_hash: "hash-one", verification: "persisted", created: true, replayed: false,
  }, ...over });
}

function view(cid = "c-one", revision = 0) {
  return <I18nProvider><KnowledgeSavePanel conversationId={cid} revision={revision} /></I18nProvider>;
}

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.setItem("platform-locale", "en");
  api.getKnowledgeSaveIntents.mockResolvedValue([intent()]);
  api.confirmKnowledgeSave.mockResolvedValue(confirmed());
  api.cancelKnowledgeSave.mockResolvedValue(intent({ state: "cancelled" }));
  api.findConversationId.mockImplementation(() => new Promise(() => {}));
  api.getConversation.mockImplementation(() => new Promise(() => {}));
});

describe("explicit observed-knowledge confirmation", () => {
  it("reads pending records, shows the exact escaped text and never approves on mount", async () => {
    const { container } = render(view());
    expect(await screen.findByText("Observed source")).toBeTruthy();
    expect(screen.getByText(intent().text)).toBeTruthy();
    expect(container.querySelector("script")).toBeNull();
    expect(screen.getByRole("link").getAttribute("href")).toBe(intent().url);
    expect(screen.getByText(translate("en", "knowledgeSave.exactText"))).toBeTruthy();
    expect(api.confirmKnowledgeSave).not.toHaveBeenCalled();
    expect(api.cancelKnowledgeSave).not.toHaveBeenCalled();
  });

  it("sends only the immutable version after the user's click, then reloads the receipt", async () => {
    render(view());
    const button = await screen.findByRole("button", { name: "Confirm save" });
    api.getKnowledgeSaveIntents.mockResolvedValue([confirmed()]);
    fireEvent.click(button);
    expect(await screen.findByText("source-one")).toBeTruthy();
    expect(api.confirmKnowledgeSave).toHaveBeenCalledExactlyOnceWith("c-one", "intent-one", "version-one");
    expect(api.getKnowledgeSaveIntents).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("button", { name: "Confirm save" })).toBeNull();
  });

  it("prevents double clicks while the save is in flight", async () => {
    let resolve!: (value: KnowledgeSaveIntent) => void;
    api.confirmKnowledgeSave.mockReturnValue(new Promise<KnowledgeSaveIntent>((r) => { resolve = r; }));
    render(view());
    const button = await screen.findByRole("button", { name: "Confirm save" });
    fireEvent.click(button);
    fireEvent.click(button);
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(api.confirmKnowledgeSave).toHaveBeenCalledTimes(1);
    api.getKnowledgeSaveIntents.mockResolvedValue([confirmed()]);
    await act(async () => resolve(confirmed()));
    expect(await screen.findByText("source-one")).toBeTruthy();
  });

  it("keeps a rejected save pending and allows an explicit retry", async () => {
    api.confirmKnowledgeSave.mockRejectedValueOnce(new Error("Version changed"));
    render(view());
    fireEvent.click(await screen.findByRole("button", { name: "Confirm save" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByText("source-one")).toBeNull();
    const button = screen.getByRole("button", { name: "Confirm save" });
    expect((button as HTMLButtonElement).disabled).toBe(false);
    api.getKnowledgeSaveIntents.mockResolvedValue([confirmed()]);
    fireEvent.click(button);
    expect(await screen.findByText("source-one")).toBeTruthy();
  });

  it("cancels explicitly and does not display a saved receipt", async () => {
    render(view());
    const button = await screen.findByRole("button", { name: "Cancel save" });
    api.getKnowledgeSaveIntents.mockResolvedValue([intent({ state: "cancelled" })]);
    fireEvent.click(button);
    expect(await screen.findByText(translate("en", "knowledgeSave.state.cancelled"))).toBeTruthy();
    expect(api.cancelKnowledgeSave).toHaveBeenCalledExactlyOnceWith("c-one", "intent-one", "version-one");
    expect(api.confirmKnowledgeSave).not.toHaveBeenCalled();
    expect(screen.queryByText("source-one")).toBeNull();
  });

  it("restores a confirmed receipt on reload without another write", async () => {
    api.getKnowledgeSaveIntents.mockResolvedValue([confirmed()]);
    render(view());
    expect(await screen.findByText("source-one")).toBeTruthy();
    expect(api.confirmKnowledgeSave).not.toHaveBeenCalled();
  });

  it("does not call a mismatched receipt verified", async () => {
    const row = confirmed();
    row.receipt!.content_hash = "different-content";
    api.getKnowledgeSaveIntents.mockResolvedValue([row]);
    render(view());
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByText(translate("en", "knowledgeSave.receipt"))).toBeNull();
  });

  it("does not verify a receipt for a different scope even when its content hash matches", async () => {
    const row = confirmed();
    row.receipt!.scope = "global";
    api.getKnowledgeSaveIntents.mockResolvedValue([row]);
    render(view());
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByText(translate("en", "knowledgeSave.receipt"))).toBeNull();
    expect(screen.queryByText("source-one")).toBeNull();
  });

  it("surfaces a failed initial read and retries without writing", async () => {
    api.getKnowledgeSaveIntents.mockRejectedValueOnce(new Error("Offline"));
    render(view());
    expect(await screen.findByRole("alert")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Refresh saved knowledge" }));
    expect(await screen.findByText("Observed source")).toBeTruthy();
    expect(api.confirmKnowledgeSave).not.toHaveBeenCalled();
  });

  it("refreshes when a turn finishes and on an explicit background refresh", async () => {
    api.getKnowledgeSaveIntents.mockResolvedValueOnce([]);
    const { rerender } = render(view());
    await screen.findByText(translate("en", "knowledgeSave.empty"));
    rerender(view("c-one", 1));
    await screen.findByText("Observed source");
    fireEvent.click(screen.getByRole("button", { name: "Refresh saved knowledge" }));
    await waitFor(() => expect(api.getKnowledgeSaveIntents).toHaveBeenCalledTimes(3));
    expect(api.confirmKnowledgeSave).not.toHaveBeenCalled();
  });

  it("does not apply a previous conversation's late read to the new conversation", async () => {
    let resolve!: (value: KnowledgeSaveIntent[]) => void;
    api.getKnowledgeSaveIntents.mockImplementation((cid: string) => cid === "c-one"
      ? new Promise<KnowledgeSaveIntent[]>((r) => { resolve = r; }) : Promise.resolve([]));
    const { rerender } = render(view());
    rerender(view("c-two"));
    await screen.findByText(translate("en", "knowledgeSave.empty"));
    await act(async () => resolve([intent()]));
    expect(screen.queryByText("Observed source")).toBeNull();
    expect(api.confirmKnowledgeSave).not.toHaveBeenCalled();
  });

  it("does not carry a late confirmation into a different conversation", async () => {
    let resolve!: (value: KnowledgeSaveIntent) => void;
    api.confirmKnowledgeSave.mockReturnValue(new Promise<KnowledgeSaveIntent>((r) => { resolve = r; }));
    const { rerender } = render(view());
    fireEvent.click(await screen.findByRole("button", { name: "Confirm save" }));
    api.getKnowledgeSaveIntents.mockResolvedValue([]);
    rerender(view("c-two"));
    await screen.findByText(translate("en", "knowledgeSave.empty"));
    await act(async () => resolve(confirmed()));
    expect(screen.queryByText("source-one")).toBeNull();
    expect(api.getKnowledgeSaveIntents).toHaveBeenLastCalledWith("c-two");
  });

  it.each(["cancelled", "expired", "revoked"] as const)("never offers confirmation for %s", async (state) => {
    api.getKnowledgeSaveIntents.mockResolvedValue([intent({ state })]);
    render(view());
    await screen.findByText("Observed source");
    expect(screen.queryByRole("button", { name: "Confirm save" })).toBeNull();
  });

  it("labels a global candidate as awaiting administrator publication, not public knowledge", async () => {
    const row = confirmed({ scope: "global" });
    row.receipt!.scope = "global";
    api.getKnowledgeSaveIntents.mockResolvedValue([row]);
    render(view());
    expect(await screen.findByText(translate("en", "knowledgeSave.globalCandidate"))).toBeTruthy();
    expect(screen.getByText(translate("en", "knowledgeSave.notAuthority"))).toBeTruthy();
  });

  it("shows project scope, observed time and truncation without hiding stored text", async () => {
    api.getKnowledgeSaveIntents.mockResolvedValue([intent({ scope: "project", project_id: "p-one", truncated: true })]);
    const { container } = render(view());
    expect(await screen.findByText(/p-one/)).toBeTruthy();
    expect(screen.getByText(translate("en", "knowledgeSave.truncated"))).toBeTruthy();
    expect(container.querySelector("time")?.getAttribute("datetime")).toBe(intent().retrieved_at);
    expect(screen.getByText(intent().text)).toBeTruthy();
  });

  it("does not turn an unsafe URL into a clickable link", async () => {
    api.getKnowledgeSaveIntents.mockResolvedValue([intent({ url: "javascript:alert(1)" })]);
    render(view());
    await screen.findByText("Observed source");
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("uses native focusable controls and translated Spanish labels", async () => {
    localStorage.setItem("platform-locale", "es");
    render(view());
    const button = await screen.findByRole("button", { name: "Confirmar guardado" });
    button.focus();
    expect(document.activeElement).toBe(button);
    expect(button.tagName).toBe("BUTTON");
    expect(screen.getByText(translate("es", "knowledgeSave.exactText"))).toBeTruthy();
    fireEvent.click(button);
    await waitFor(() => expect(api.confirmKnowledgeSave).toHaveBeenCalledTimes(1));
  });
});

describe("the real Conversation seam", () => {
  it("rehydrates the approval panel when an existing conversation is opened", async () => {
    render(<I18nProvider><Conversation initialConversationId="c-one" onCoordinateClick={() => {}} /></I18nProvider>);
    expect(await screen.findByText("Observed source")).toBeTruthy();
    expect(api.getKnowledgeSaveIntents).toHaveBeenCalledWith("c-one");
    expect(api.confirmKnowledgeSave).not.toHaveBeenCalled();
  });

  it("reloads proposed saves after the live turn completes, without autoapproval or a second model call", async () => {
    api.getKnowledgeSaveIntents.mockResolvedValueOnce([]);
    let finish!: () => void;
    api.ask.mockImplementation(async (options: AskOptions) => {
      options.onConversationId?.("c-one");
      await new Promise<void>((resolve) => { finish = resolve; });
      options.onEvent({ type: "text", text: "Review the fetched source before saving." });
      options.onEvent({ type: "done", usage: {}, ledger: [], lanes: {}, disclaimer: "" });
      return "c-one";
    });
    render(<I18nProvider><Conversation onCoordinateClick={() => {}} /></I18nProvider>);
    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "Research and propose a save" } });
    fireEvent.keyDown(input, { key: "Enter" });
    await screen.findByText(translate("en", "knowledgeSave.empty"));
    await act(async () => finish());
    expect(await screen.findByRole("button", { name: "Confirm save" })).toBeTruthy();
    expect(api.getKnowledgeSaveIntents).toHaveBeenCalledTimes(2);
    expect(api.confirmKnowledgeSave).not.toHaveBeenCalled();
    expect(api.ask).toHaveBeenCalledTimes(1);
  });
});
