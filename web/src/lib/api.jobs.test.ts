import { afterEach, describe, expect, it, vi } from "vitest";
import { getJob, listJobs, requestJobCancel, startAgentJob } from "./api";

afterEach(() => vi.unstubAllGlobals());

const job = {
  id: "job-1",
  name: "agent_turn",
  status: "running",
  conversation_id: "conv-1",
  started_at: 1,
  ended_at: null,
  exit_detail: null,
  progress: { phase: "status", stage: "working", detail: "measuring" },
};

describe("durable agent job API", () => {
  it("starts a job without opening a long-lived stream", async () => {
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      expect(init?.method).toBe("POST");
      expect(JSON.parse(String(init?.body))).toMatchObject({
        message: "measure this",
        conversation_id: "conv-1",
        plan_mode: false,
        web_mode: "search",
      });
      return new Response(JSON.stringify({ conversation_id: "conv-1", job }), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = await startAgentJob({
      message: "measure this",
      conversationId: "conv-1",
      planMode: false,
      webMode: "search",
    });
    expect(result.job.id).toBe("job-1");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("lists active jobs for reload recovery and polls/cancels by id", async () => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST") return new Response(JSON.stringify(job), { status: 200 });
      if (url.includes("/jobs/job-1")) return new Response(JSON.stringify(job), { status: 200 });
      return new Response(JSON.stringify({ jobs: [job], runner: {} }), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const listed = await listJobs({
      conversationId: "conv-1",
      status: ["queued", "running"],
    });
    expect(listed.jobs[0].id).toBe("job-1");
    expect(fetchMock.mock.calls[0][0]).toContain(
      "/jobs?conversation_id=conv-1&status=queued%2Crunning",
    );
    expect((await getJob("job-1")).status).toBe("running");
    expect((await requestJobCancel("job-1")).id).toBe("job-1");
    expect(fetchMock.mock.calls[2][0]).toContain("/jobs/job-1/cancel-request");
  });
});
