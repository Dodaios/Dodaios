import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ChatTopicBar, TurnTopicPicker } from "./ChatTopicBar";
import type { TimelineItem, TurnItem } from "./reduce";
import { applyFinalAnswersOnly, filterItemsByTopic } from "@/lib/chatTopicsFilter";
import { useChatTopicsStore } from "@/store/chatTopics";

function makeTurn(id: string, blocks: TurnItem["blocks"], status: TurnItem["status"] = "done"): TurnItem {
  return {
    type: "turn",
    id,
    provider: "claude-api",
    model: "claude-sonnet-5",
    effort: "high",
    runner: "api",
    status,
    startedMs: 1000,
    durationMs: 500,
    error: null,
    usage: null,
    liveUsage: null,
    costUsd: null,
    blocks,
    codingThreads: [],
  };
}

describe("ChatTopicBar", () => {
  beforeEach(() => {
    useChatTopicsStore.getState().resetForTests();
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("loads topics, creates a topic with current model, applies per-topic model on select, and toggles final answers only", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (method === "GET" && url.endsWith("/topics")) {
        return new Response(
          JSON.stringify({
            session_id: "s-1",
            topics: [
              {
                topic_id: "topic-arch",
                session_id: "s-1",
                name: "Architecture",
                provider: "openai-codex",
                model: "gpt-5.4",
                created_ms: 100,
                updated_ms: 100,
                turn_count: 2,
              },
            ],
            turn_topics: { "turn-1": "topic-arch" },
          }),
          { status: 200 },
        );
      }
      if (method === "POST" && url.endsWith("/topics")) {
        const body = JSON.parse(String(init?.body ?? "{}")) as {
          name: string;
          provider: string;
          model: string;
        };
        return new Response(
          JSON.stringify({
            topic: {
              topic_id: "topic-new",
              session_id: "s-1",
              name: body.name,
              provider: body.provider,
              model: body.model,
              created_ms: 200,
              updated_ms: 200,
              turn_count: 0,
            },
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const onApplyModel = vi.fn();
    render(
      <ChatTopicBar
        sessionId="s-1"
        currentProvider="claude-api"
        currentModel="claude-opus-5"
        onApplyModel={onApplyModel}
      />,
    );

    const archChip = await screen.findByTestId("topic-chip-topic-arch");
    fireEvent.click(archChip);
    expect(onApplyModel).toHaveBeenCalledWith("openai-codex", "gpt-5.4");
    expect(useChatTopicsStore.getState().bySession["s-1"]?.activeTopicId).toBe("topic-arch");

    // Create a new topic capturing current composer provider/model.
    fireEvent.click(screen.getByTestId("topic-add-button"));
    fireEvent.change(screen.getByTestId("topic-create-input"), { target: { value: "Billing" } });
    fireEvent.click(screen.getByTestId("topic-create-submit"));

    await waitFor(() => {
      expect(screen.getByTestId("topic-chip-topic-new")).toBeTruthy();
    });
    const postCall = fetchMock.mock.calls.find(([, init]) => (init?.method ?? "GET") === "POST");
    expect(JSON.parse(String(postCall?.[1]?.body))).toEqual({
      name: "Billing",
      provider: "claude-api",
      model: "claude-opus-5",
    });

    // Toggle "Final answers only".
    const toggle = screen.getByTestId("final-answers-only-toggle");
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    expect(useChatTopicsStore.getState().finalAnswersOnly).toBe(true);
  });

  it("reclassifies a turn via TurnTopicPicker without re-running the LLM", async () => {
    const onAssign = vi.fn();
    render(
      <TurnTopicPicker
        turnId="turn-42"
        topics={[
          {
            topic_id: "topic-a",
            session_id: "s-1",
            name: "Alpha",
            provider: "",
            model: "",
            created_ms: 1,
            updated_ms: 1,
            turn_count: 1,
          },
          {
            topic_id: "topic-b",
            session_id: "s-1",
            name: "Beta",
            provider: "",
            model: "",
            created_ms: 2,
            updated_ms: 2,
            turn_count: 0,
          },
        ]}
        assignedTopicId="topic-a"
        onAssign={onAssign}
      />,
    );

    const select = screen.getByTestId("turn-topic-select-turn-42");
    expect(select.getAttribute("data-value")).toBe("topic-a");
    fireEvent.click(select);
    fireEvent.click(await screen.findByRole("option", { name: "Beta" }));
    expect(onAssign).toHaveBeenCalledWith("turn-42", "topic-b");
    fireEvent.click(select);
    fireEvent.click(await screen.findByRole("option", { name: "No topic" }));
    expect(onAssign).toHaveBeenCalledWith("turn-42", null);
  });
});

describe("chatTopicsFilter", () => {
  it("filters timeline items to the selected topic along with each turn's user prompt", () => {
    const items: TimelineItem[] = [
      { type: "user", id: "u-1", text: "Explain architecture", attachments: [], tsMs: 10 },
      makeTurn("t-1", [{ kind: "text", id: "b-1", text: "Arch answer" }]),
      { type: "user", id: "u-2", text: "Fix bug", attachments: [], tsMs: 20 },
      makeTurn("t-2", [{ kind: "text", id: "b-2", text: "Bug answer" }]),
    ];

    const filtered = filterItemsByTopic(items, "topic-bug", {
      "t-1": "topic-arch",
      "t-2": "topic-bug",
    });
    expect(filtered.map((item) => item.id)).toEqual(["u-2", "t-2"]);
  });

  it("hides intermediate thinking and completed tools in final-answers-only mode while preserving pending approvals", () => {
    const turn = makeTurn("t-1", [
      { kind: "reasoning", id: "r-1", text: "Thinking...", durationMs: 400, live: false, startedMs: 10 },
      {
        kind: "tool",
        callId: "c-1",
        name: "read_file",
        input: { path: "a.py" },
        output: "ok",
        isError: false,
        durationMs: 12,
        startedMs: 1000,
        approval: null,
      },
      {
        kind: "tool",
        callId: "c-2",
        name: "run_cmd",
        input: {},
        output: null,
        isError: false,
        durationMs: null,
        startedMs: 1005,
        approval: { approvalId: "ap-1", summary: "Run command", decision: null },
      },
      { kind: "text", id: "txt-mid", text: "Intermediate note" },
      {
        kind: "tool",
        callId: "c-3",
        name: "grep",
        input: {},
        output: "match",
        isError: false,
        durationMs: 8,
        startedMs: 1010,
        approval: null,
      },
      { kind: "text", id: "txt-final", text: "Final answer." },
    ]);

    const result = applyFinalAnswersOnly([turn], true);
    const outTurn = result[0] as TurnItem;
    expect(outTurn.blocks.map((b) => (b.kind === "tool" ? b.callId : b.id))).toEqual([
      "c-2",
      "txt-final",
    ]);
  });
});
