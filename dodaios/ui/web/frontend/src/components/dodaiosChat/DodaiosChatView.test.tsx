import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  ASIDE_ASKED,
  SIDE_THREAD_STARTED,
  type NoticeItem,
  type TimelineItem,
} from "@/components/agentchat/reduce";
import { chronological, typingRow } from "@/components/agentchat/chronology";
import { SidebarHead } from "@/components/layout/SidebarHead";
import { newestSent } from "@/hooks/useChatScrollFollow";
import { resolveBottomWorkingStatus } from "./DodaiosChatView";
import {
  DodaiosMessageRow,
  DodaiosSideAnswerRow,
  DodaiosSideMessageRow,
  DodaiosTurnPartRow,
} from "./DodaiosMessageRow";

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

  it("renders assistant replies as separate chat bubbles with zero reasoning or activity traces", () => {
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
          kind: "text",
          id: "x-1",
          text: "Sure, checking the files now.",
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
          id: "x-2",
          text: "Everything is ready to proceed.",
        },
      ],
    };

    render(<DodaiosMessageRow item={item} onDecide={vi.fn()} />);
    expect(screen.queryByTestId("dodaios-reasoning-trace")).toBeNull();
    expect(screen.queryByTestId("dodaios-activity-trace")).toBeNull();
    expect(screen.queryByTestId("dodaios-turn-thinking")).toBeNull();

    const bubbles = screen.getAllByTestId("dodaios-assistant-prose");
    expect(bubbles).toHaveLength(2);
    expect(bubbles[0].className).toContain("dodaios-assistant-bubble");
    expect(bubbles[0].textContent).toContain("Sure, checking the files now.");
    expect(bubbles[1].className).toContain("dodaios-assistant-bubble");
    expect(bubbles[1].textContent).toContain("Everything is ready to proceed.");
  });

  it("shows live animated Dodaios working status below interim bubbles while a turn is running", () => {
    const item: TimelineItem = {
      type: "turn",
      id: "turn-live",
      provider: "anthropic",
      model: "opus",
      effort: "medium",
      runner: "api",
      status: "running",
      startedMs: 1_000,
      durationMs: null,
      usage: null,
      liveUsage: null,
      costUsd: null,
      error: null,
      blocks: [
        {
          kind: "text",
          id: "x-1",
          text: "On it, copying the videos to your machine.",
        },
        {
          kind: "tool",
          callId: "c-live",
          name: "search_files",
          input: { query: "videos" },
          output: null,
          isError: false,
          durationMs: null,
          approval: null,
          startedMs: 1_500,
        },
      ],
    };

    render(<DodaiosMessageRow item={item} onDecide={vi.fn()} />);
    expect(screen.getByTestId("dodaios-assistant-prose").textContent).toContain(
      "On it, copying the videos to your machine.",
    );
    expect(screen.getByTestId("dodaios-turn-thinking")).toBeTruthy();
    expect(screen.getByTestId("pet-mark")).toBeTruthy();
    expect(screen.getByTestId("dodaios-working-label").className).toContain("dodaios-status-shimmer");
  });

  it("renders side-thread notices as normal user and assistant bubbles instead of raw notice text", () => {
    const runningSide: NoticeItem = {
      type: "notice",
      id: "side-live-1",
      kind: SIDE_THREAD_STARTED,
      text: "Check the other branch too while you work.",
      agentName: "",
      agentId: "",
      status: "",
      tsMs: 2_000,
      data: { side_id: "s-1" },
      resolved: "",
    };

    const { rerender } = render(<DodaiosMessageRow item={runningSide} onDecide={vi.fn()} />);
    expect(screen.queryByTestId("dodaios-notice")).toBeNull();
    expect(screen.getByTestId("dodaios-user-text").textContent).toBe(
      "Check the other branch too while you work.",
    );
    expect(screen.getByTestId("dodaios-side-thinking")).toBeTruthy();

    const finishedSide: NoticeItem = {
      ...runningSide,
      resolved: "done",
      data: {
        side_id: "s-1",
        messages: ["Looking at the other branch now.", "The other branch is clean."],
      },
    };
    rerender(<DodaiosMessageRow item={finishedSide} onDecide={vi.fn()} />);
    expect(screen.queryByTestId("dodaios-side-thinking")).toBeNull();
    const bubbles = screen.getAllByTestId("dodaios-assistant-prose");
    expect(bubbles).toHaveLength(2);
    expect(bubbles[0].textContent).toContain("Looking at the other branch now.");
    expect(bubbles[1].textContent).toContain("The other branch is clean.");
  });

  it("renders chronological side-thread rows and turn parts cleanly", () => {
    const notice: NoticeItem = {
      type: "notice",
      id: "side-2",
      kind: SIDE_THREAD_STARTED,
      text: "Quick status check?",
      agentName: "",
      agentId: "",
      status: "",
      tsMs: 3_000,
      data: { side_id: "s-2", messages: ["All green."] },
      resolved: "done",
    };

    render(
      <>
        <DodaiosTurnPartRow
          part={{
            type: "turn_part",
            id: "tp-1",
            turn: {
              type: "turn",
              id: "t-1",
              provider: "anthropic",
              model: "opus",
              effort: "medium",
              runner: "api",
              status: "running",
              startedMs: 1_000,
              durationMs: null,
              usage: null,
              liveUsage: null,
              costUsd: null,
              error: null,
              blocks: [],
            },
            blocks: [{ kind: "text", id: "b-1", text: "Starting the build now." }],
          }}
        />
        <DodaiosSideMessageRow item={notice} />
        <DodaiosSideAnswerRow
          item={notice}
          part={{ closing: true, messages: ["All green."] }}
          showTyping={false}
        />
      </>,
    );

    expect(screen.getByTestId("dodaios-user-text").textContent).toBe("Quick status check?");
    const bubbles = screen.getAllByTestId("dodaios-assistant-prose");
    expect(bubbles).toHaveLength(2);
    expect(bubbles[0].textContent).toContain("Starting the build now.");
    expect(bubbles[1].textContent).toContain("All green.");
  });

  it("treats mid-turn side-thread messages as newest sent for scroll follow", () => {
    const items: TimelineItem[] = [
      { type: "user", id: "u-1", text: "First message", attachments: [], tsMs: 1_000 },
      {
        type: "notice",
        id: "side-scroll-1",
        kind: SIDE_THREAD_STARTED,
        text: "Second message while busy",
        agentName: "",
        agentId: "",
        status: "",
        tsMs: 2_000,
        data: { side_id: "s-scroll" },
        resolved: "",
      },
    ];
    expect(newestSent(items)).toEqual({ id: "side-scroll-1", index: 1 });
  });

  it("renders aside, dequeued, and context_reset notices properly without raw notice fallback", () => {
    const aside: NoticeItem = {
      type: "notice",
      id: "aside-1",
      kind: ASIDE_ASKED,
      text: "What model are you using?",
      agentName: "",
      agentId: "",
      status: "",
      tsMs: 1_000,
      data: { aside_id: "a-1", answer: "Gemini 4 Neon." },
      resolved: "done",
    };
    const { rerender } = render(<DodaiosMessageRow item={aside} onDecide={vi.fn()} />);
    expect(screen.queryByTestId("dodaios-notice")).toBeNull();
    expect(screen.getByTestId("dodaios-user-text").textContent).toBe("What model are you using?");
    expect(screen.getByTestId("dodaios-assistant-prose").textContent).toContain("Gemini 4 Neon.");

    const dequeued: NoticeItem = {
      ...aside,
      id: "dq-1",
      kind: "message_dequeued",
      text: "Retry this message",
      data: { queue_id: "q-1", status: "failed" },
    };
    rerender(<DodaiosMessageRow item={dequeued} onDecide={vi.fn()} />);
    expect(screen.queryByTestId("dodaios-notice")).toBeNull();
    expect(screen.getByTestId("dodaios-dequeued-message")).toBeTruthy();
    expect(screen.getByTestId("dodaios-user-text").textContent).toBe("Retry this message");

    const switched: NoticeItem = {
      ...aside,
      id: "sw-1",
      kind: "seat_switched",
      text: "Switched seat",
      data: {},
    };
    const { container } = render(<DodaiosMessageRow item={switched} onDecide={vi.fn()} />);
    expect(container.firstChild).toBeNull();
  });

  it("resolves the working status indicator for the bottom slot below all messages", () => {
    const runningTurn: TimelineItem = {
      type: "turn",
      id: "turn-bg",
      provider: "antigravity",
      model: "gemini-4-neon",
      effort: "medium",
      runner: "agy-cli",
      status: "running",
      startedMs: 1_000,
      durationMs: null,
      usage: null,
      liveUsage: null,
      costUsd: null,
      error: null,
      blocks: [
        { kind: "text", id: "t-1", text: "Started the background agent.", tsMs: 1_500 },
      ],
    };
    const sideMsg: NoticeItem = {
      type: "notice",
      id: "side-bottom",
      kind: SIDE_THREAD_STARTED,
      text: "Send continue to the restarted agents.",
      agentName: "",
      agentId: "",
      status: "",
      tsMs: 2_000,
      data: { side_id: "s-bottom" },
      resolved: "",
    };

    const ordered = chronological([runningTurn, sideMsg]);
    const activeTypingId = typingRow(ordered);
    const status = resolveBottomWorkingStatus(ordered, activeTypingId, false);
    expect(status).not.toBeNull();
    expect(status?.testId).toBe("dodaios-turn-thinking");
    // The user's side message is ordered before the running turn so the bottom
    // status indicator always renders underneath it.
    const sideIdx = ordered.findIndex((r) => r.kind === "side_message");
    expect(sideIdx).toBeGreaterThanOrEqual(0);
    expect(sideIdx).toBeLessThan(ordered.length - 1);
  });

  it("prefers authoritative finished notice messages over stale live side-thread snapshots", () => {
    const finishedNotice: NoticeItem = {
      type: "notice",
      id: "side-race",
      kind: SIDE_THREAD_STARTED,
      text: "Check all five agents.",
      agentName: "",
      agentId: "",
      status: "",
      tsMs: 1_000,
      data: {
        side_id: "s-race",
        finished_ms: 5_000,
        messages: ["Checking the five agents now.", "All five agents are back online."],
        message_times: [1_500, 4_900],
      },
      resolved: "done",
    };

    // Simulate the live WebSocket closing before the final assistant_text arrived.
    const staleLive = new Map<string, TimelineItem[]>([
      [
        "s-race",
        [
          {
            type: "turn",
            id: "side-turn-1",
            provider: "antigravity",
            model: "gemini-4-neon",
            effort: "medium",
            runner: "agy-cli",
            status: "running",
            startedMs: 1_100,
            durationMs: null,
            usage: null,
            liveUsage: null,
            costUsd: null,
            error: null,
            blocks: [{ kind: "text", id: "b-1", text: "Checking the five agents now.", tsMs: 1_500 }],
          },
        ],
      ],
    ]);

    const rows = chronological([finishedNotice], staleLive);
    const answers = rows.filter((r) => r.kind === "side_answer");
    expect(answers).toHaveLength(1);
    const part = answers[0].kind === "side_answer" ? answers[0].part : null;
    expect(part && "messages" in part ? part.messages : []).toEqual([
      "Checking the five agents now.",
      "All five agents are back online.",
    ]);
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
