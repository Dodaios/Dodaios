import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { FactoryOrder } from "./orders";

/**
 * Where the person's words go. An answer given on the handheld must reach the
 * thread that asked, by its id, exactly once, and a new order must be an
 * ordinary coding thread. These tests hold the live source to that, with the
 * app's own request functions replaced by recorders.
 */

const calls: [string, ...unknown[]][] = [];
let consumed = false;

beforeAll(() => {
  vi.resetModules();
  vi.doMock("@/lib/agentChatApi", () => ({
    answerAgentChatQuestion: async (...args: unknown[]) => { calls.push(["answer", ...args]); },
    submitAgentChatQuestion: async (...args: unknown[]) => { calls.push(["submit", ...args]); },
    resolveAgentChatApproval: async (...args: unknown[]) => { calls.push(["approval", ...args]); },
    replyToAgentChatQuestion: async (...args: unknown[]) => { calls.push(["reply", ...args]); return { consumed, question_id: "q1" }; },
    sendAgentChatMessage: async (...args: unknown[]) => { calls.push(["send", ...args]); return { turn_id: "t" }; },
    createAgentChatSession: async (input: unknown) => { calls.push(["create", input]); return { session_id: "new-thread" }; },
    fetchLeadSession: async () => { calls.push(["lead"]); return { session_id: "lead-thread" }; },
    json: async () => ({ orders: [] }),
  }));
});

afterAll(() => {
  vi.doUnmock("@/lib/agentChatApi");
  vi.resetModules();
});

function order(over: Partial<FactoryOrder> = {}): FactoryOrder {
  return {
    session_id: "thread-a", code: "aaaaaa", title: "A", provider: "p", agent: "codex", agent_label: "Agent", model: "", folder: "f", started_by: "",
    running: true, updated_ms: 1, order: { turn_id: "t1", number: 1, text: "Do it", started_ms: 1 }, state: "question", waiting_on: [],
    question: { id: "q1", kind: "question", asked_ms: 1, tool: "", summary: "", prompts: [{ text: "Which?", options: [{ label: "One", description: "" }, { label: "Two", description: "" }], multi: false, recommended: null }] },
    revisions: 0, files: 0, revision: null, lineage: [], changed: [], check: null, checks: 0, artifacts: [], finished: null, seq: 1, ...over,
  };
}

describe("the live source", () => {
  beforeEach(() => {
    calls.length = 0;
    consumed = false;
  });

  it("answers the question of the thread that asked, once", async () => {
    const { orderSource } = await import("./source");
    await orderSource(false).answer(order(), [{ option: 1 }]);
    expect(calls).toEqual([["answer", "thread-a", "q1", 0, { optionIndex: 1 }]]);
  });

  it("sends the person's own words as the answer", async () => {
    const { orderSource } = await import("./source");
    await orderSource(false).answer(order(), [{ text: "Neither" }]);
    expect(calls).toEqual([["answer", "thread-a", "q1", 0, { text: "Neither" }]]);
  });

  it("answers a card of several questions in one go, skipping what was left open", async () => {
    const { orderSource } = await import("./source");
    const prompt = { text: "Which?", options: [], multi: false, recommended: null };
    const card = order({ question: { id: "q2", kind: "question", asked_ms: 1, tool: "", summary: "", prompts: [prompt, prompt, prompt] } });
    await orderSource(false).answer(card, [{ option: 0 }, { text: "blue" }]);
    expect(calls).toEqual([["submit", "thread-a", "q2", [{ option_index: 0 }, { text: "blue" }, { skip: true }]]]);
  });

  it("refuses to answer a thread that asks nothing", async () => {
    const { orderSource } = await import("./source");
    await expect(orderSource(false).answer(order({ question: null }), [{ option: 0 }])).rejects.toThrow();
    expect(calls).toEqual([]);
  });

  it("allows or declines what exactly that thread asked permission for", async () => {
    const { orderSource } = await import("./source");
    const asking = order({ question: { id: "ap1", kind: "approval", asked_ms: 1, tool: "Bash", summary: "rm x", prompts: [] } });
    await orderSource(false).decide(asking, true);
    await orderSource(false).decide(asking, false);
    expect(calls).toEqual([["approval", "thread-a", "ap1", "allow"], ["approval", "thread-a", "ap1", "deny"]]);
  });

  it("takes a message to a thread with an open question as its answer, and sends it only once", async () => {
    const { orderSource } = await import("./source");
    consumed = true;
    await orderSource(false).send(order(), "Take the second");
    expect(calls).toEqual([["reply", "thread-a", "Take the second"]]);
    calls.length = 0;
    consumed = false;
    await orderSource(false).send(order(), "Take the second");
    expect(calls).toEqual([["reply", "thread-a", "Take the second"], ["send", "thread-a", "Take the second"]]);
  });

  it("sends a plain message to the named thread and to no other", async () => {
    const { orderSource } = await import("./source");
    await orderSource(false).send(order({ question: null, state: "working" }), "Also add a test");
    expect(calls).toEqual([["send", "thread-a", "Also add a test"]]);
  });

  it("places a new order as an ordinary coding thread of the chosen agent, in the chosen folder", async () => {
    const { orderSource } = await import("./source");
    const id = await orderSource(false).dispatch({ provider: "openai-codex", agent: "codex", agentLabel: "Agent", cwd: "C:/work/app", text: "Fix the parser" });
    expect(id).toBe("new-thread");
    expect(calls).toEqual([
      ["create", { provider: "openai-codex", cwd: "C:/work/app", surface: "agent" }],
      ["send", "new-thread", "Fix the parser"],
    ]);
  });

  it("hands a request to the assistant through its own conversation", async () => {
    const { orderSource } = await import("./source");
    await orderSource(false).askAssistant("Have someone fix the parser");
    expect(calls).toEqual([["lead"], ["send", "lead-thread", "Have someone fix the parser"]]);
  });
});
