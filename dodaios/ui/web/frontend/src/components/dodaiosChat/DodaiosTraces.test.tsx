import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { ReasoningBlock, ToolBlock } from "@/components/agentchat/reduce";
import { DodaiosActivityTrace } from "./DodaiosActivityTrace";
import { DodaiosReasoningTrace } from "./DodaiosReasoningTrace";

afterEach(cleanup);

describe("DodaiosReasoningTrace", () => {
  it("starts collapsed and expands to show duration header and one-line steps", () => {
    const blocks: ReasoningBlock[] = [
      {
        kind: "reasoning",
        id: "r-1",
        text: "**Inspect installed skills**\n- Compare existing guidelines\nDecide on foreground agents",
        durationMs: 253_000, // 4m 13s
        live: false,
        startedMs: 1_000,
      },
    ];

    render(<DodaiosReasoningTrace blocks={blocks} />);

    const toggle = screen.getByTestId("dodaios-reasoning-toggle");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(toggle.textContent).toContain("Decide on foreground agents");
    expect(screen.queryByTestId("dodaios-reasoning-panel")).toBeNull();

    fireEvent.click(toggle);

    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByTestId("dodaios-reasoning-duration").textContent).toBe("Thought for 4m 13s");
    const steps = screen.getByTestId("dodaios-reasoning-steps");
    expect(steps.textContent).toContain("Inspect installed skills");
    expect(steps.textContent).toContain("Compare existing guidelines");
    expect(steps.textContent).toContain("Decide on foreground agents");

    fireEvent.click(toggle);
    expect(screen.queryByTestId("dodaios-reasoning-panel")).toBeNull();
  });

  it("shows formatted short duration when reasoning text is redacted", () => {
    const blocks: ReasoningBlock[] = [
      {
        kind: "reasoning",
        id: "r-2",
        text: "",
        durationMs: 12_000,
        live: false,
        startedMs: 1_000,
      },
    ];

    render(<DodaiosReasoningTrace blocks={blocks} />);
    const toggle = screen.getByTestId("dodaios-reasoning-toggle");
    expect(toggle.textContent).toBe("Thought for 12s");
  });
});

describe("DodaiosActivityTrace", () => {
  it("collapses/expands summary and expands individual step details", () => {
    const tools: ToolBlock[] = [
      {
        kind: "tool",
        callId: "call-1",
        name: "add_task",
        input: { title: "Check existing skills", description: "Read local skills and search catalog" },
        output: "Task added successfully",
        isError: false,
        durationMs: 120,
        approval: null,
        startedMs: 1_000,
      },
      {
        kind: "tool",
        callId: "call-2",
        name: "load_skill",
        input: { skill: "frontend-design" },
        output: null,
        isError: false,
        durationMs: 40,
        approval: null,
        startedMs: 1_100,
      },
      {
        kind: "tool",
        callId: "call-3",
        name: "spawn_agent",
        input: { description: "Research design patterns" },
        output: "Found 4 references",
        isError: false,
        durationMs: 2_000,
        approval: null,
        startedMs: 1_200,
        subagent: {
          description: "Research design patterns",
          agentType: "research",
          model: "default",
          prompt: "Inspect visual references and summarize key principles",
          background: false,
          threadId: "t-1",
          status: "done",
          summary: "Summarized 4 visual reference systems",
          activity: "",
          lastTool: "",
          tokens: null,
          toolUses: 3,
          durationMs: 2_000,
          startedMs: 1_200,
          finishedMs: 3_200,
          blocks: [],
        },
      },
    ];

    render(<DodaiosActivityTrace tools={tools} />);

    const toggle = screen.getByTestId("dodaios-activity-toggle");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(toggle.textContent).toBe("Ran 2 actions, spawned 1 agent");
    expect(screen.queryByTestId("dodaios-activity-panel")).toBeNull();

    fireEvent.click(toggle);

    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByTestId("dodaios-activity-panel")).toBeTruthy();

    const step1 = screen.getByTestId("dodaios-activity-step-call-1");
    const step1Btn = step1.querySelector("button")!;
    expect(step1Btn.textContent).toContain("Added task");
    expect(step1Btn.textContent).toContain("Check existing skills");
    expect(screen.queryByTestId("dodaios-activity-detail-call-1")).toBeNull();

    fireEvent.click(step1Btn);
    const detail1 = screen.getByTestId("dodaios-activity-detail-call-1");
    expect(detail1.textContent).toContain("Request");
    expect(detail1.textContent).toContain("Description");
    expect(detail1.textContent).toContain("Read local skills and search catalog");
    expect(detail1.textContent).toContain("Result");
    expect(detail1.textContent).toContain("Task added successfully");
  });
});
