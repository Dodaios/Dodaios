import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { LiveAgentMap, extractLiveAgents } from "./LiveAgentMap";
import type { TimelineItem, TurnItem } from "./reduce";

function makeTurnWithSubagents(): TurnItem {
  return {
    type: "turn",
    id: "turn-1",
    provider: "anthropic",
    model: "test-model",
    effort: "medium",
    runner: "acp",
    status: "running",
    startedMs: 1_000,
    durationMs: null,
    usage: null,
    liveUsage: null,
    costUsd: null,
    error: null,
    blocks: [
      {
        kind: "tool",
        callId: "call-1",
        name: "delegate_task",
        input: {},
        output: null,
        isError: false,
        durationMs: null,
        approval: null,
        startedMs: 1_100,
        subagent: {
          description: "Inspect auth module",
          agentType: "research",
          model: "fast",
          prompt: "Check auth",
          background: true,
          threadId: "sub-1",
          status: "running",
          summary: "",
          activity: "Reading token validator",
          lastTool: "read_file",
          tokens: null,
          toolUses: 2,
          durationMs: null,
          startedMs: 1_100,
          finishedMs: null,
          blocks: [],
        },
      },
      {
        kind: "tool",
        callId: "call-2",
        name: "delegate_task",
        input: {},
        output: "All unit tests pass",
        isError: false,
        durationMs: 2_500,
        approval: null,
        startedMs: 1_200,
        subagent: {
          description: "Run test suite",
          agentType: "verifier",
          model: "fast",
          prompt: "Run tests",
          background: false,
          threadId: "sub-2",
          status: "done",
          summary: "14 tests passed with zero warnings.",
          activity: "",
          lastTool: "run_tests",
          tokens: 500,
          toolUses: 1,
          durationMs: 2_500,
          startedMs: 1_200,
          finishedMs: 3_700,
          blocks: [],
        },
      },
    ],
  };
}

describe("LiveAgentMap", () => {
  afterEach(() => {
    cleanup();
  });

  it("extracts subagents across runners without hardcoding any CLI", () => {
    const items: TimelineItem[] = [makeTurnWithSubagents()];
    const agents = extractLiveAgents(items);
    expect(agents).toHaveLength(2);
    expect(agents[0]).toMatchObject({ id: "sub-1", label: "Inspect auth module", status: "running" });
    expect(agents[1]).toMatchObject({ id: "sub-2", label: "Run test suite", status: "done" });
  });

  it("renders nothing when there are no delegated subagents", () => {
    const { container } = render(<LiveAgentMap items={[]} />);
    expect(container.innerHTML).toBe("");
  });

  it("renders status badges and toggles expandable summary on click", () => {
    render(<LiveAgentMap items={[makeTurnWithSubagents()]} />);
    expect(screen.getByTestId("live-agent-map")).toBeTruthy();

    const runningChip = screen.getByTestId("live-agent-chip-sub-1");
    expect(runningChip.getAttribute("data-status")).toBe("running");

    const doneChip = screen.getByTestId("live-agent-chip-sub-2");
    expect(doneChip.getAttribute("data-status")).toBe("done");
    expect(screen.queryByTestId("live-agent-summary")).toBeNull();

    fireEvent.click(doneChip);
    const summary = screen.getByTestId("live-agent-summary");
    expect(summary.textContent).toContain("14 tests passed with zero warnings.");

    fireEvent.click(doneChip);
    expect(screen.queryByTestId("live-agent-summary")).toBeNull();
  });
});
