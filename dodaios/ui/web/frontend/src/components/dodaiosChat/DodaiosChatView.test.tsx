import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { TimelineItem } from "@/components/agentchat/reduce";
import { SidebarHead } from "@/components/layout/SidebarHead";
import { DodaiosMessageRow } from "./DodaiosMessageRow";

afterEach(cleanup);

describe("DodaiosMessageRow", () => {
  it("shows 'Show more' toggle on long user prompts and expands/collapses on click", () => {
    const longPrompt = [
      "Line one of a detailed orchestrator brief.",
      "Line two explaining the architecture and constraints.",
      "Line three detailing the visual layout expectations.",
      "Line four listing the exact acceptance criteria.",
      "Line five covering keyboard shortcuts and voice mode.",
      "Line six ensuring we exceed five lines clearly.",
    ].join("\n");

    const item: TimelineItem = {
      type: "user",
      id: "u-long",
      text: longPrompt,
      attachments: [],
      tsMs: 1_000,
    };

    render(<DodaiosMessageRow item={item} onDecide={vi.fn()} />);

    const expandBtn = screen.getByTestId("dodaios-user-expand");
    expect(expandBtn.textContent).toBe("Show more");
    expect(screen.getByTestId("dodaios-user-text").className).toContain("dodaios-user-bubble-clamped");

    fireEvent.click(expandBtn);
    expect(expandBtn.textContent).toBe("Show less");
    expect(screen.getByTestId("dodaios-user-text").className).not.toContain("dodaios-user-bubble-clamped");
  });

  it("does not show 'Show more' toggle on short user prompts", () => {
    const item: TimelineItem = {
      type: "user",
      id: "u-short",
      text: "Summarize today's open tasks.",
      attachments: [],
      tsMs: 1_000,
    };

    render(<DodaiosMessageRow item={item} onDecide={vi.fn()} />);
    expect(screen.queryByTestId("dodaios-user-expand")).toBeNull();
  });

  it("renders assistant turn with reasoning trace, activity trace, and prose without bubble", () => {
    const item: TimelineItem = {
      type: "turn",
      id: "turn-1",
      provider: "anthropic",
      model: "opus",
      effort: "high",
      runner: "api",
      status: "done",
      startedMs: 1_000,
      durationMs: 3_000,
      usage: null,
      liveUsage: null,
      costUsd: null,
      error: null,
      blocks: [
        {
          kind: "reasoning",
          id: "r-1",
          text: "Reviewing workspace state",
          durationMs: 4_000,
          live: false,
          startedMs: 1_000,
        },
        {
          kind: "tool",
          callId: "c-1",
          name: "read_file",
          input: { file_path: "README.md" },
          output: "contents",
          isError: false,
          durationMs: 80,
          approval: null,
          startedMs: 1_500,
        },
        {
          kind: "text",
          id: "x-1",
          text: "Everything is ready to proceed.",
        },
      ],
    };

    render(<DodaiosMessageRow item={item} onDecide={vi.fn()} />);
    expect(screen.getByTestId("dodaios-reasoning-trace")).toBeTruthy();
    expect(screen.getByTestId("dodaios-activity-trace")).toBeTruthy();
    expect(screen.getByTestId("dodaios-assistant-prose").textContent).toContain(
      "Everything is ready to proceed.",
    );
  });
});

describe("SidebarHead Dodaios placement", () => {
  it("renders 'Dodaios' at the very top of the sidebar above '+ New'", () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <SidebarHead />
      </QueryClientProvider>,
    );

    const dodaiosBtn = screen.getByTestId("sidebar-assistant");
    const newChatBtn = screen.getByTestId("sidebar-new-chat");

    expect(screen.getByTestId("sidebar-assistant-name").textContent).toBe("Dodaios");
    // Dodaios must precede + New in DOM order.
    expect(
      Boolean(dodaiosBtn.compareDocumentPosition(newChatBtn) & Node.DOCUMENT_POSITION_FOLLOWING),
    ).toBe(true);
  });
});
