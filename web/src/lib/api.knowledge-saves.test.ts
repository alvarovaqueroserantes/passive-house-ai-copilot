import { afterEach, describe, expect, it, vi } from "vitest";
import { cancelKnowledgeSave, confirmKnowledgeSave, getKnowledgeSaveIntents } from "./api";

afterEach(() => vi.unstubAllGlobals());

describe("knowledge-save API contract", () => {
  it("reads the conversation-scoped records without browser cache", async () => {
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ intents: [] })));
    vi.stubGlobal("fetch", fetch);
    expect(await getKnowledgeSaveIntents("c/one")).toEqual([]);
    expect(fetch).toHaveBeenCalledWith(expect.stringContaining("/conversations/c%2Fone/knowledge-saves"), { cache: "no-store" });
  });

  it.each([["confirm", confirmKnowledgeSave], ["cancel", cancelKnowledgeSave]] as const)(
    "%s sends an immutable version, never source text, URL, scope or owner", async (action, call) => {
      const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ intent: { state: "confirmed" } })));
      vi.stubGlobal("fetch", fetch);
      await call("c/one", "i/two", "v-three");
      const [url, request] = fetch.mock.calls[0];
      expect(url).toContain(`/conversations/c%2Fone/knowledge-saves/i%2Ftwo/${action}`);
      expect(request.method).toBe("POST");
      expect(JSON.parse(request.body)).toEqual({ intent_version: "v-three" });
    },
  );

  it("keeps a backend rejection as an error", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: "Expired" }), { status: 409 })));
    await expect(confirmKnowledgeSave("c", "i", "v")).rejects.toMatchObject({ status: 409, message: "Expired" });
  });
});
