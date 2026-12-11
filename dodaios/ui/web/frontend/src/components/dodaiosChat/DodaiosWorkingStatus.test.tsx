import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { TurnBlock } from "@/components/agentchat/reduce";
import {
  DodaiosWorkingStatus,
  resolveLiveStatus,
  resolveLiveStatusLabel,
} from "./DodaiosWorkingStatus";

afterEach(cleanup);

const mockT = (key: string): string => {
  const dict: Record<string, string> = {
    "work_trace.thinking": "Thinking…",
    "work_trace.working": "Working…",
    "agent_chat.live_reply": "Writing…",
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

describe("resolveLiveStatus", () => {
  it("falls back to thinking state when no blocks exist yet", () => {
    expect(resolveLiveStatus([], mockT)).toEqual({
      label: "Thinking…",
      petState: "thinking",
      motionKind: "thinking",
    });
    expect(resolveLiveStatusLabel(undefined, mockT)).toBe("Thinking…");
  });

  it("uses searching animation for search and listing tools", () => {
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
    expect(resolveLiveStatus(blocks, mockT)).toEqual({
      label: "Searching files",
      petState: "searching",
      motionKind: "searching",
    });
  });

  it("uses talking animation while streaming an assistant reply", () => {
    const blocks: TurnBlock[] = [
      {
        kind: "text",
        id: "x-1",
        text: "Drafting the response",
      },
    ];
    expect(resolveLiveStatus(blocks, mockT)).toEqual({
      label: "Writing…",
      petState: "talking",
      motionKind: "talking",
    });
  });

  it("uses error animation when recovering from a failed tool call", () => {
    const blocks: TurnBlock[] = [
      {
        kind: "tool",
        callId: "c-err",
        name: "run_command",
        input: {},
        output: "Permission denied",
        isError: true,
        durationMs: 120,
        approval: null,
        startedMs: 1_000,
      },
    ];
    expect(resolveLiveStatus(blocks, mockT)).toEqual({
      label: "Working…",
      petState: "error",
      motionKind: "error",
    });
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
    expect(resolveLiveStatus(blocks, mockT)).toEqual({
      label: "Downloading posts",
      petState: "working",
      motionKind: "working",
    });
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
    expect(resolveLiveStatus(blocks, mockT)).toEqual({
      label: "Using Gmail",
      petState: "working",
      motionKind: "working",
    });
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
    expect(resolveLiveStatus(blocks, mockT)).toEqual({
      label: "Thinking…",
      petState: "thinking",
      motionKind: "thinking",
    });
  });
});

describe("DodaiosWorkingStatus", () => {
  it("renders a larger bare Dodaios PetMark with activity-driven animation and shimmering label", () => {
    const blocks: TurnBlock[] = [
      {
        kind: "tool",
        callId: "c-search",
        name: "search_files",
        input: {},
        output: null,
        isError: false,
        durationMs: null,
        approval: null,
        startedMs: 1_000,
      },
    ];
    render(<DodaiosWorkingStatus blocks={blocks} label="Loading posts" />);

    const status = screen.getByTestId("dodaios-working-status");
    expect(status.getAttribute("role")).toBe("status");
    expect(status.getAttribute("data-activity-kind")).toBe("searching");

    const petMark = screen.getByTestId("pet-mark");
    expect(petMark).toBeTruthy();
    expect(petMark.style.width).toBe("36px");
    expect(petMark.style.height).toBe("36px");

    const label = screen.getByTestId("dodaios-working-label");
    expect(label.textContent).toBe("Loading posts");
    expect(label.className).toContain("dodaios-status-shimmer");
  });
});
