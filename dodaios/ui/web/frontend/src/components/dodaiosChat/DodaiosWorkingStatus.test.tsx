import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { TurnBlock } from "@/components/agentchat/reduce";
import {
  DodaiosWorkingStatus,
  extractReasoningHeadline,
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
    "work_trace.status_reading_target": "Reading {target}",
    "work_trace.status_editing_target": "Editing {target}",
    "work_trace.status_creating_target": "Creating {target}",
    "work_trace.status_searching_target": "Searching {target}",
    "work_trace.status_browsing_target": "Scanning {target}",
    "work_trace.status_running_target": "Running {target}",
    "work_trace.status_checking_target": "Checking {target}",
    "work_trace.status_agent_target": "Working on {target}",
    "work_trace.status_think_1": "Thinking it through",
    "work_trace.status_think_2": "Checking the context",
    "work_trace.status_think_3": "Working out the next step",
    "work_trace.status_think_4": "Putting the answer together",
  };
  return dict[key] ?? key;
};

describe("resolveLiveStatus", () => {
  it("cycles through natural thinking phrases when no blocks exist yet", () => {
    expect(resolveLiveStatus([], mockT, 0)).toEqual({
      label: "Thinking it through",
      petState: "thinking",
      motionKind: "thinking",
      isGenericThinking: true,
    });
    expect(resolveLiveStatusLabel(undefined, mockT, 1)).toBe("Checking the context");
    expect(resolveLiveStatusLabel(undefined, mockT, 2)).toBe("Working out the next step");
  });

  it("includes the concrete search target and uses searching animation", () => {
    const blocks: TurnBlock[] = [
      {
        kind: "tool",
        callId: "c-1",
        name: "search_workspace",
        input: { query: "coding agent" },
        output: null,
        isError: false,
        durationMs: null,
        approval: null,
        startedMs: 1_000,
      },
    ];
    expect(resolveLiveStatus(blocks, mockT)).toEqual({
      label: "Searching coding agent",
      petState: "searching",
      motionKind: "searching",
    });
  });

  it("includes the file basename for read and edit tools", () => {
    const blocks: TurnBlock[] = [
      {
        kind: "tool",
        callId: "c-read",
        name: "read_file",
        input: { file_path: "C:/repo/src/DodaiosChatView.tsx" },
        output: null,
        isError: false,
        durationMs: null,
        approval: null,
        startedMs: 1_000,
      },
    ];
    expect(resolveLiveStatus(blocks, mockT)).toEqual({
      label: "Reading DodaiosChatView.tsx",
      petState: "working",
      motionKind: "working",
    });
  });

  it("uses explicit toolSummary / description when provided", () => {
    const blocks: TurnBlock[] = [
      {
        kind: "tool",
        callId: "c-cmd",
        name: "run_command",
        input: { toolSummary: "Check running coding agents", CommandLine: "git status" },
        output: null,
        isError: false,
        durationMs: null,
        approval: null,
        startedMs: 1_000,
      },
    ];
    expect(resolveLiveStatus(blocks, mockT)).toEqual({
      label: "Check running coding agents",
      petState: "working",
      motionKind: "working",
    });
  });

  it("extracts the latest bold reasoning headline without leaking multi-paragraph dumps", () => {
    const blocks: TurnBlock[] = [
      {
        kind: "reasoning",
        id: "r-1",
        text: "**Inspecting workspace threads**\nLooking at session state...\n**Checking coding agent spawn flow**\nMore internal detail here.",
        durationMs: null,
        live: true,
        startedMs: 1_000,
      },
    ];
    expect(extractReasoningHeadline(blocks)).toBe("Checking coding agent spawn flow");
    expect(resolveLiveStatus(blocks, mockT)).toEqual({
      label: "Checking coding agent spawn flow",
      petState: "thinking",
      motionKind: "thinking",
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

  it("falls back cleanly when reasoning has long unstructured prose without a bold heading", () => {
    const blocks: TurnBlock[] = [
      {
        kind: "reasoning",
        id: "r-long",
        text: "First paragraph of internal chain of thought that should stay hidden.\nSecond paragraph with more internal details.",
        durationMs: null,
        live: true,
        startedMs: 1_000,
      },
    ];
    expect(resolveLiveStatus(blocks, mockT, 0)).toEqual({
      label: "Thinking it through",
      petState: "thinking",
      motionKind: "thinking",
      isGenericThinking: true,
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
        input: { query: "videos" },
        output: null,
        isError: false,
        durationMs: null,
        approval: null,
        startedMs: 1_000,
      },
    ];
    render(<DodaiosWorkingStatus blocks={blocks} />);

    const status = screen.getByTestId("dodaios-working-status");
    expect(status.getAttribute("role")).toBe("status");
    expect(status.getAttribute("data-activity-kind")).toBe("searching");

    const petMark = screen.getByTestId("pet-mark");
    expect(petMark).toBeTruthy();
    expect(petMark.style.width).toBe("40px");
    expect(petMark.style.height).toBe("40px");

    const label = screen.getByTestId("dodaios-working-label");
    expect(label.textContent).toBe("Searching videos");
    expect(label.className).toContain("dodaios-status-shimmer");
  });
});
