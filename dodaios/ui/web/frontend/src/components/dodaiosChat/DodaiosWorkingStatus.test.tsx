import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { TurnBlock } from "@/components/agentchat/reduce";
import { DodaiosWorkingStatus, resolveLiveStatusLabel } from "./DodaiosWorkingStatus";

afterEach(cleanup);

const mockT = (key: string): string => {
  const dict: Record<string, string> = {
    "work_trace.thinking": "Thinking…",
    "work_trace.working": "Working…",
    "work_trace.live_activity_search": "Searching files",
    "work_trace.live_activity_read": "Reading files",
    "work_trace.live_activity_edit": "Editing files",
    "work_trace.live_activity_write": "Creating files",
    "work_trace.live_activity_list": "Listing files",
    "work_trace.live_activity_command": "Running commands",
    "work_trace.live_activity_memory": "Updating memory",
    "work_trace.live_activity_tools": "Using tools",
    "work_trace.live_integration_used": "Using {service}",
  };
  return dict[key] ?? key;
};

describe("resolveLiveStatusLabel", () => {
  it("falls back to thinking when no blocks exist yet", () => {
    expect(resolveLiveStatusLabel([], mockT)).toBe("Thinking…");
    expect(resolveLiveStatusLabel(undefined, mockT)).toBe("Thinking…");
  });

  it("maps running tool blocks to concise localized activity phrases", () => {
    const blocks: TurnBlock[] = [
      {
        kind: "tool",
        callId: "c-1",
        name: "search_workspace",
        input: { query: "videos" },
        output: null,
        isError: false,
        durationMs: null,
        approval: null,
        startedMs: 1_000,
      },
    ];
    expect(resolveLiveStatusLabel(blocks, mockT)).toBe("Searching files");
  });

  it("uses subagent activity or description when a subagent is running", () => {
    const blocks: TurnBlock[] = [
      {
        kind: "tool",
        callId: "c-2",
        name: "spawn_agent",
        input: {},
        output: null,
        isError: false,
        durationMs: null,
        approval: null,
        startedMs: 1_000,
        subagent: {
          description: "Copying videos locally",
          agentType: "worker",
          model: "default",
          prompt: "Copy videos",
          background: false,
          threadId: "t-1",
          status: "running",
          summary: "",
          activity: "Downloading posts",
          lastTool: "",
          tokens: null,
          toolUses: 1,
          durationMs: null,
          startedMs: 1_000,
          finishedMs: null,
          blocks: [],
        },
      },
    ];
    expect(resolveLiveStatusLabel(blocks, mockT)).toBe("Downloading posts");
  });

  it("formats service-prefixed integration tools cleanly", () => {
    const blocks: TurnBlock[] = [
      {
        kind: "tool",
        callId: "c-3",
        name: "gmail__send_draft",
        input: {},
        output: null,
        isError: false,
        durationMs: null,
        approval: null,
        startedMs: 1_000,
      },
    ];
    expect(resolveLiveStatusLabel(blocks, mockT)).toBe("Using Gmail");
  });

  it("never leaks raw reasoning text into the status line", () => {
    const blocks: TurnBlock[] = [
      {
        kind: "reasoning",
        id: "r-1",
        text: "Internal chain of thought that should stay hidden",
        durationMs: null,
        live: true,
        startedMs: 1_000,
      },
    ];
    expect(resolveLiveStatusLabel(blocks, mockT)).toBe("Thinking…");
  });
});

describe("DodaiosWorkingStatus", () => {
  it("renders the Dodaios PetMark with a shimmering status label", () => {
    render(<DodaiosWorkingStatus label="Loading posts" />);

    const status = screen.getByTestId("dodaios-working-status");
    expect(status.getAttribute("role")).toBe("status");
    expect(screen.getByTestId("pet-mark")).toBeTruthy();

    const label = screen.getByTestId("dodaios-working-label");
    expect(label.textContent).toBe("Loading posts");
    expect(label.className).toContain("dodaios-status-shimmer");
  });
});
