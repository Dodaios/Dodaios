import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { reconcileParkedWaiting } from "@/components/agentchat/backgroundWork";
import {
  ASIDE_ASKED,
  SIDE_THREAD_STARTED,
  EMPTY_TIMELINE,
  reduceEvent,
  type NoticeItem,
  type TimelineItem,
  type TurnItem,
} from "@/components/agentchat/reduce";
import { chronological, typingRow } from "@/components/agentchat/chronology";
import { resetThreadLinksForTests } from "@/components/agentic/threads/CodingAgentLink";
import { useThreadChatStore } from "@/components/agentic/threads/threadModel";
import { SidebarHead } from "@/components/layout/SidebarHead";
import { useStatusLightStore } from "@/components/layout/statusLightStore";
import { newestSent } from "@/hooks/useChatScrollFollow";
import type { AgentChatSession } from "@/lib/agentChatApi";
import { createAgentChatStore } from "@/store/agentChat";
import { collectWaitingAgents, liveWorkingStatus, resolveBottomWorkingStatus } from "./DodaiosChatView";
import {
  formatCompactNoticeText,
  isSuppressedDodaiosNotice,
  withoutSuppressedDodaiosNotices,
} from "./dodaiosNotices";
import {
  DodaiosMessageRow,
  DodaiosSideAnswerRow,
  DodaiosSideMessageRow,
  DodaiosTurnPartRow,
} from "./DodaiosMessageRow";
import { DodaiosWorkingStatus } from "./DodaiosWorkingStatus";

afterEach(() => {
  cleanup();
  resetThreadLinksForTests();
  useThreadChatStore.setState({ sessions: [], activeSession: null });
  useStatusLightStore.setState({ light: null, error: false });
  vi.unstubAllGlobals();
});

describe("current work in a long-lived chat", () => {
  it("ends the thinking animation when a reply finishes with an earlier delegation still pending", () => {
    let timeline = EMPTY_TIMELINE;
    function send(kind: string, turn_id: string, data = {}) {
      const seq = timeline.lastSeq + 1;
      timeline = reduceEvent(timeline, { seq, ts_ms: seq * 100, kind, payload: { turn_id, ...data } });
    }
    send("turn_started", "earlier");
    send("turn_finished", "earlier", {
      status: "done", background: ["Private task"], background_agents: [{ id: "job", name: "Private task" }],
    });
    const status = (liveId: string | null, awaiting = false) =>
      liveWorkingStatus(chronological(timeline.items), liveId, awaiting);
    expect(status(null, true)?.testId).toBe("dodaios-awaiting-turn");
    send("turn_started", "image");
    const view = render(<DodaiosWorkingStatus {...status("image")} />);
    expect(screen.getByTestId("pet-mark")).toBeTruthy();

    send("turn_finished", "image", { status: "done" });
    view.rerender(<DodaiosWorkingStatus {...status(null)} />);
    expect(screen.queryByTestId("pet-mark")).toBeNull();
    expect(screen.queryByTestId("dodaios-turn-thinking")).toBeNull();
    expect(screen.getByRole("status").textContent).toBe("Waiting for agents (1)");

    send("background_wait", "earlier", { tasks: [], agents: [] });
    expect(status(null)).toBeNull();
  });

  it.each(["done", "cancelled", "error"])("ignores an older orphan after the latest turn is %s", (status) => {
    const prior = reduceEvent(EMPTY_TIMELINE, {
      seq: 1, ts_ms: 100, kind: "turn_started", payload: { turn_id: "lost" },
    });
    const active = reduceEvent(prior, {
      seq: 2, ts_ms: 200, kind: "turn_started", payload: { turn_id: "current" },
    });
    expect(liveWorkingStatus(chronological(active.items), "current", false)?.turn?.id).toBe("current");
    const ended = reduceEvent(active, {
      seq: 3, ts_ms: 300, kind: "turn_finished", payload: { turn_id: "current", status },
    });
    const ordered = chronological(ended.items);
    expect(typingRow(ordered)).toBe("lost");
    expect(liveWorkingStatus(ordered, null, false)).toBeNull();
    expect(liveWorkingStatus(ordered, null, true)?.testId).toBe("dodaios-awaiting-turn");
  });
});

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

  it("draws a picked plugin and a node request in a sent message as chips", () => {
    const figma = {
      id: "plugin:figma", label: "Figma", description: "", category: "plugins" as const, group: "", brand: "figma",
      available: true, tool_names: [], skill: "",
    };
    const item: TimelineItem = {
      type: "user", id: "u-chips", text: "[node: slides]\nfrom @figma please", attachments: [], toolChoices: [figma], tsMs: 1_000,
    };
    render(<DodaiosMessageRow item={item} onDecide={vi.fn()} />);
    expect(screen.getByTestId("node-request-chip").textContent).toBe("Dodaios Slides");
    expect(screen.getByTestId("dodaios-user-text").textContent).toBe("Dodaios Slidesfrom Figma please");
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

  it("localizes connection status without exposing the fallback text", () => {
    const item: NoticeItem = {
      type: "notice", id: "net", kind: "network_waiting", text: "raw fallback",
      agentName: "", agentId: "", status: "", tsMs: 1, data: {}, resolved: "",
    };
    const view = render(<DodaiosMessageRow item={item} onDecide={vi.fn()} />);
    expect(screen.getByRole("status").textContent).toContain("waiting for network");
    view.rerender(<DodaiosMessageRow item={{ ...item, kind: "network_resumed" }} onDecide={vi.fn()} />);
    expect(screen.getByRole("status").textContent).toContain("Reconnected");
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

  it("aggregates 3 main-turn agents + 1 parallel side-thread agent into Waiting for agents (4) and decrements as they finish", () => {
    const makeTurn = (
      id: string,
      waitingAgents: { id: string; name: string }[],
      reasoningText: string,
    ): TurnItem => ({
      type: "turn",
      id,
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
      waitingOn: waitingAgents.map((a) => a.name),
      waitingAgents,
      blocks: [
        { kind: "text", id: `${id}-text`, text: "Agents launched.", tsMs: 1_200 },
        {
          kind: "reasoning",
          id: `${id}-wait`,
          text: reasoningText,
          durationMs: null,
          live: false,
          startedMs: 1_300,
        },
      ],
    });

    const sideNotice: NoticeItem = {
      type: "notice",
      id: "side-pet",
      kind: SIDE_THREAD_STARTED,
      text: "Spawn a new Neon agent for Pet animations.",
      agentName: "",
      agentId: "",
      status: "",
      tsMs: 2_000,
      data: { side_id: "s-pet" },
      resolved: "",
    };

    const mainAgents = [
      { id: "coding-thread:job-1", name: "Fix Missed Spawns" },
      { id: "coding-thread:job-2", name: "Compact Screenshots" },
      { id: "coding-thread:job-3", name: "Side Thread Media" },
    ];
    const sideAgent = { id: "coding-thread:job-4", name: "Dodaios Pet Working Animations" };

    // 1. All 4 agents running (3 on main turn + 1 on parallel side thread).
    const mainTurn4 = makeTurn(
      "turn-main",
      mainAgents,
      "Waiting for agents (3): Fix Missed Spawns, Compact Screenshots, Side Thread Media.\n",
    );
    const sideTurn1 = makeTurn(
      "turn-side",
      [sideAgent],
      "Waiting for agents (1): Dodaios Pet Working Animations.\n",
    );
    const ordered4 = chronological([mainTurn4, sideNotice], new Map([["s-pet", [sideTurn1]]]));
    const status4 = resolveBottomWorkingStatus(ordered4, typingRow(ordered4), false);
    expect(status4?.waitingAgents).toHaveLength(4);

    const { rerender } = render(
      <DodaiosWorkingStatus
        blocks={status4?.blocks}
        waitingAgents={status4?.waitingAgents}
        testId={status4?.testId}
      />,
    );
    expect(screen.getByTestId("dodaios-wait-count").textContent).toBe("4");

    // 2. One main-turn agent finishes -> count decrements to 3.
    const mainTurn3 = makeTurn(
      "turn-main",
      mainAgents.slice(1),
      "Waiting for agents (2): Compact Screenshots, Side Thread Media.\n",
    );
    const ordered3 = chronological([mainTurn3, sideNotice], new Map([["s-pet", [sideTurn1]]]));
    const status3 = resolveBottomWorkingStatus(ordered3, typingRow(ordered3), false);
    expect(status3?.waitingAgents).toHaveLength(3);
    rerender(
      <DodaiosWorkingStatus
        blocks={status3?.blocks}
        waitingAgents={status3?.waitingAgents}
        testId={status3?.testId}
      />,
    );
    expect(screen.getByTestId("dodaios-wait-count").textContent).toBe("3");

    // 3. Side-thread agent finishes and side thread resolves -> main turn's 2 agents remain shown.
    const finishedSide: NoticeItem = {
      ...sideNotice,
      resolved: "done",
      data: { side_id: "s-pet", messages: ["Pet animations are done."] },
    };
    const ordered2 = chronological([mainTurn3, finishedSide]);
    const status2 = resolveBottomWorkingStatus(ordered2, typingRow(ordered2), false);
    expect(status2?.waitingAgents).toHaveLength(2);
    rerender(
      <DodaiosWorkingStatus
        blocks={status2?.blocks}
        waitingAgents={status2?.waitingAgents}
        testId={status2?.testId}
      />,
    );
    expect(screen.getByTestId("dodaios-wait-count").textContent).toBe("2");

    // 4. All remaining agents finish -> bottom waiting status clears.
    const mainTurnDone: TurnItem = {
      ...mainTurn3,
      status: "done",
      durationMs: 5_000,
      waitingOn: [],
      waitingAgents: [],
    };
    const ordered0 = chronological([mainTurnDone, finishedSide]);
    expect(resolveBottomWorkingStatus(ordered0, typingRow(ordered0), false)).toBeNull();
  });

  it("deduplicates waited-on agents by job/agent ID across parked turns and running turns, and updates parked turns via background_wait", () => {
    let tl = EMPTY_TIMELINE;
    tl = reduceEvent(tl, {
      seq: 1,
      ts_ms: 1_000,
      kind: "turn_started",
      payload: { turn_id: "t-parked", provider: "antigravity", model: "gemini-4-neon", effort: "medium", runner: "agy-cli" },
    });
    tl = reduceEvent(tl, {
      seq: 2,
      ts_ms: 1_500,
      kind: "turn_finished",
      payload: {
        turn_id: "t-parked",
        status: "done",
        background: ["Agent Alpha", "Agent Beta", "Agent Gamma"],
        background_agents: [
          { id: "coding-thread:a", name: "Agent Alpha" },
          { id: "coding-thread:b", name: "Agent Beta" },
          { id: "coding-thread:c", name: "Agent Gamma" },
        ],
      },
    });
    tl = reduceEvent(tl, {
      seq: 3,
      ts_ms: 2_000,
      kind: "turn_started",
      payload: { turn_id: "t-live", provider: "antigravity", model: "gemini-4-neon", effort: "medium", runner: "agy-cli" },
    });
    // Live turn references one duplicate ID (`coding-thread:a`) plus a new 4th agent (`coding-thread:d`).
    tl = reduceEvent(tl, {
      seq: 4,
      ts_ms: 2_200,
      kind: "background_wait",
      payload: {
        turn_id: "t-live",
        tasks: ["Agent Alpha", "Dodaios Pet Working Animations"],
        agents: [
          { id: "coding-thread:a", name: "Agent Alpha" },
          { id: "coding-thread:d", name: "Dodaios Pet Working Animations" },
        ],
      },
    });

    const orderedBefore = chronological(tl.items);
    const aggregated = collectWaitingAgents(orderedBefore);
    expect(aggregated.map((a) => a.id)).toEqual([
      "coding-thread:a",
      "coding-thread:b",
      "coding-thread:c",
      "coding-thread:d",
    ]);

    // Parked agent Beta completes -> backend emits background_wait for t-parked.
    tl = reduceEvent(tl, {
      seq: 5,
      ts_ms: 3_000,
      kind: "background_wait",
      payload: {
        turn_id: "t-parked",
        tasks: ["Agent Alpha", "Agent Gamma"],
        agents: [
          { id: "coding-thread:a", name: "Agent Alpha" },
          { id: "coding-thread:c", name: "Agent Gamma" },
        ],
      },
    });

    const orderedAfter = chronological(tl.items);
    const afterIds = collectWaitingAgents(orderedAfter).map((a) => a.id);
    expect(afterIds).toEqual(["coding-thread:a", "coding-thread:c", "coding-thread:d"]);
  });

  it("excludes ancient/settled historical background waits and shows only the 2 genuinely active agents", () => {
    let tl = EMPTY_TIMELINE;
    // 1. Historical finished turns from weeks ago with legacy `background` strings (no clearing event).
    tl = reduceEvent(tl, {
      seq: 1,
      ts_ms: 1_000,
      kind: "turn_started",
      payload: { turn_id: "t-old-1", provider: "antigravity", model: "gemini-4-neon", effort: "medium", runner: "agy-cli" },
    });
    tl = reduceEvent(tl, {
      seq: 2,
      ts_ms: 1_500,
      kind: "turn_finished",
      payload: {
        turn_id: "t-old-1",
        status: "done",
        background: ["Chat-Output wie Grok", "Review PR #1804", "Agent-Prompts ohne Git-Bremsen"],
      },
    });
    // 2. Another historical turn with structured `background_agents` that settled across an app restart.
    tl = reduceEvent(tl, {
      seq: 3,
      ts_ms: 2_000,
      kind: "turn_started",
      payload: { turn_id: "t-old-2", provider: "antigravity", model: "gemini-4-neon", effort: "medium", runner: "agy-cli" },
    });
    tl = reduceEvent(tl, {
      seq: 4,
      ts_ms: 2_500,
      kind: "turn_finished",
      payload: {
        turn_id: "t-old-2",
        status: "done",
        background: ["Old Restarted Agent 1", "Old Restarted Agent 2"],
        background_agents: [
          { id: "coding-thread:stale-1", name: "Old Restarted Agent 1" },
          { id: "coding-thread:stale-2", name: "Old Restarted Agent 2" },
        ],
      },
    });
    // 3. Current parked turn that genuinely still has 2 live running agents.
    tl = reduceEvent(tl, {
      seq: 5,
      ts_ms: 3_000,
      kind: "turn_started",
      payload: { turn_id: "t-current", provider: "antigravity", model: "gemini-4-neon", effort: "medium", runner: "agy-cli" },
    });
    tl = reduceEvent(tl, {
      seq: 6,
      ts_ms: 3_500,
      kind: "turn_finished",
      payload: {
        turn_id: "t-current",
        status: "done",
        background: [
          "Redesign Settings & Plugins As Centered Overlay Modal",
          "Survive App Restarts For Dodaios Lead Turns",
        ],
        background_agents: [
          { id: "coding-thread:live-1", name: "Redesign Settings & Plugins As Centered Overlay Modal" },
          { id: "coding-thread:live-2", name: "Survive App Restarts For Dodaios Lead Turns" },
        ],
      },
    });

    // Even before snapshot reconciliation, legacy `t-old-1` strings are ignored.
    const beforeReconcile = collectWaitingAgents(chronological(tl.items));
    expect(beforeReconcile.some((a) => a.name.includes("Review PR #1804"))).toBe(false);

    // Backend snapshot authoritatively confirms only `t-current`'s 2 agents are still live.
    const reconciled = reconcileParkedWaiting(
      tl,
      {
        "t-current": [
          { id: "coding-thread:live-1", name: "Redesign Settings & Plugins As Centered Overlay Modal" },
          { id: "coding-thread:live-2", name: "Survive App Restarts For Dodaios Lead Turns" },
        ],
      },
      false,
    );

    const ordered = chronological(reconciled.items);
    const active = collectWaitingAgents(ordered);
    expect(active).toHaveLength(2);
    expect(active.map((a) => a.id)).toEqual(["coding-thread:live-1", "coding-thread:live-2"]);

    const status = resolveBottomWorkingStatus(ordered, typingRow(ordered), false);
    expect(status?.waitingAgents).toHaveLength(2);
    render(
      <DodaiosWorkingStatus
        blocks={status?.blocks}
        waitingAgents={status?.waitingAgents}
        testId={status?.testId}
      />,
    );
    const label = screen.getByTestId("dodaios-wait-count").textContent ?? "";
    expect(label).toBe("2");
    expect(label).not.toContain("Review PR #1804");
    expect(label).not.toContain("Chat-Output wie Grok");

    // Once all parked waits finish (backend reports `{}`), the bottom indicator disappears.
    const cleared = reconcileParkedWaiting(tl, {}, false);
    const orderedCleared = chronological(cleared.items);
    expect(collectWaitingAgents(orderedCleared)).toEqual([]);
    expect(resolveBottomWorkingStatus(orderedCleared, typingRow(orderedCleared), false)).toBeNull();
  });

  it("renders live-updating status indicators on inline thread:<id> chips in assistant replies", async () => {
    const threadId = "9f8e7d6c5b4a39281716151413121110";
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: true,
        json: async () => ({
          found: true,
          session_id: threadId,
          code: "9f8e7d",
          title: "Fix chat screenshots",
          agent: "claude",
          agent_label: "Claude Code",
          state: "idle",
        }),
      })),
    );
    const makeSession = (overrides: Partial<AgentChatSession>): AgentChatSession => ({
      session_id: threadId,
      code: "9f8e7d",
      title: "Fix chat screenshots",
      provider: "claude",
      model: "opus",
      effort: "high",
      cwd: "/repo",
      permission_mode: "auto",
      vendor_session: null,
      created_ms: 1_000,
      updated_ms: 2_000,
      message_count: 2,
      preview: "",
      running: false,
      ...overrides,
    });
    useThreadChatStore.setState({ sessions: [makeSession({ running: true, message_count: 0 })] });

    const item: TimelineItem = {
      type: "turn",
      id: "turn-thread-chip",
      provider: "antigravity",
      model: "gemini-4-neon",
      effort: "high",
      runner: "agy-cli",
      status: "done",
      startedMs: 1_000,
      durationMs: 2_000,
      usage: null,
      liveUsage: null,
      costUsd: null,
      error: null,
      blocks: [
        {
          kind: "text",
          id: "x-chip",
          text: `Working on [Fix chat screenshots](thread:${threadId}).`,
        },
      ],
    };

    render(<DodaiosMessageRow item={item} onDecide={vi.fn()} />);
    await waitFor(() =>
      expect(screen.getByTestId("coding-agent-link-status").getAttribute("data-status")).toBe("starting"),
    );

    const transitions: Array<[Partial<AgentChatSession>, string]> = [
      [{ running: true, message_count: 2 }, "busy"],
      [{ running: true, pending_questions: ["q1"] }, "needs_input"],
      [{ running: false, outcome: "error" }, "needs_attention"],
      [{ running: false, outcome: "done" }, "idle"],
    ];
    for (const [patch, expected] of transitions) {
      act(() => {
        useThreadChatStore.setState({ sessions: [makeSession(patch)] });
      });
      expect(screen.getByTestId("coding-agent-link-status").getAttribute("data-status")).toBe(expected);
    }
  });

  it("renders user-attached screenshots as compact thumbnails that open full-size in the lightbox", () => {
    const item: TimelineItem = {
      type: "user",
      id: "u-shots",
      text: "Please check these two screenshots.",
      attachments: [
        { name: "shot-1.png", kind: "image", describedBy: "vision", url: "/api/outputs/shot-1.png" },
        { name: "shot-2.png", kind: "image", describedBy: "vision", url: "/api/outputs/shot-2.png" },
        { name: "notes.txt", kind: "file", describedBy: "text" },
      ],
      tsMs: 1_000,
    };

    render(<DodaiosMessageRow item={item} onDecide={vi.fn()} />);

    const strip = screen.getByTestId("dodaios-user-screenshots");
    expect(strip.className).toContain("flex-wrap");
    expect(strip.className).toContain("justify-end");
    expect(strip.className).toContain("max-w-[min(68%,540px)]");

    const tiles = within(strip).getAllByTestId("dodaios-user-screenshot");
    expect(tiles).toHaveLength(2);
    for (const tile of tiles) {
      const btn = within(tile).getByRole("button");
      expect(btn.className).toContain("h-24");
      expect(btn.className).toContain("w-36");
      expect(btn.className).not.toContain("max-h-[520px]");
      const img = within(tile).getByRole("img");
      expect(img.className).toContain("object-cover");
    }

    // Clicking a thumbnail opens the full-size lightbox with gallery controls.
    fireEvent.click(within(tiles[0]).getByRole("button"));
    const viewer = screen.getByTestId("chat-media-viewer");
    expect(within(viewer).getByRole("img", { name: "shot-1.png" }).className).toContain("object-contain");
    expect(within(viewer).getByTestId("chat-media-gallery-count").textContent).toBe("1 of 2");
  });

  it("renders assistant markdown screenshots in compact layout with full-size lightbox on click", () => {
    const item: TimelineItem = {
      type: "turn",
      id: "turn-shot",
      provider: "anthropic",
      model: "opus",
      effort: "medium",
      runner: "api",
      status: "done",
      startedMs: 1_000,
      durationMs: 1_500,
      usage: null,
      liveUsage: null,
      costUsd: null,
      error: null,
      blocks: [
        {
          kind: "text",
          id: "x-shot",
          text: "Here is the preview:\n\n![Captured UI](/api/outputs/captured.png)",
        },
      ],
    };

    render(<DodaiosMessageRow item={item} onDecide={vi.fn()} />);
    const media = screen.getByTestId("chat-media");
    expect(media.getAttribute("data-layout")).toBe("compact");
    const img = screen.getByRole("img", { name: "Captured UI" });
    expect(img.className).toContain("max-h-[200px]");
    expect(img.className).not.toContain("max-h-[520px]");

    fireEvent.click(screen.getByRole("button", { name: /Captured UI/ }));
    const viewer = screen.getByTestId("chat-media-viewer");
    expect(within(viewer).getByRole("img", { name: "Captured UI" }).getAttribute("src")).toBe(
      "/api/outputs/captured.png",
    );
  });

  it("suppresses raw multi-paragraph delegation_report and delegation_result walls in main chat and live side threads", () => {
    const rawDelegationWall = [
      "Locale catalogs are updated. Next I will update `activityModel.ts`, `DodaiosChatView.tsx`, and `DodaiosWorkingStatus.tsx`.",
      "All 72 tests passed; `scripts/agent_land.py` lands commit `bc7730005a` on `main`.",
      "### Root causes found in live events",
      "1. **`call_mcp_tool` wrapper** — [workingStatusCopy.ts](file:///C:/Users/Administrator/Desktop/Personal%20Jarvis/dodaios/ui/web/frontend/src/components/dodaiosChat/workingStatusCopy.ts)",
      "### What changed",
      "- **[DodaiosWorkingStatus.tsx](file:///C:/Users/Administrator/Desktop/Personal%20Jarvis/dodaios/ui/web/frontend/src/components/dodaiosChat/DodaiosWorkingStatus.tsx):** Unwraps `call_mcp_tool`.",
      "### Open items",
      "- No open points or pending decisions.",
    ].join("\n\n");

    const suppressedKinds: Array<{ kind: string; data: Record<string, unknown> }> = [
      {
        kind: "delegation_report",
        data: {
          turn_id: "turn-side-1",
          agent_name: "Antigravity · Context-Aware Live Working Status Indicator",
          report: JSON.stringify({ status: "completed", report: rawDelegationWall }),
        },
      },
      { kind: "delegation_result", data: { agent_name: "Antigravity" } },
      { kind: "team_report", data: { agent_name: "Lead" } },
      { kind: "agent_report", data: { agent_name: "Worker" } },
      { kind: "society_message", data: { agent_name: "Scout", report: rawDelegationWall } },
      { kind: "society_result", data: { agent_name: "Scout", report: rawDelegationWall } },
      {
        kind: "custom_worker_completion",
        data: { agent_name: "Worker", report: rawDelegationWall },
      },
    ];

    for (const entry of suppressedKinds) {
      let tl = EMPTY_TIMELINE;
      tl = reduceEvent(tl, {
        seq: 26,
        ts_ms: 5_000,
        kind: "notice",
        payload: {
          kind: entry.kind,
          status: "completed",
          text: rawDelegationWall,
          ...entry.data,
        },
      });
      const [notice] = tl.items;
      expect(notice.type).toBe("notice");
      expect(isSuppressedDodaiosNotice(notice)).toBe(true);
      expect(withoutSuppressedDodaiosNotices(tl.items)).toEqual([]);

      const { container } = render(<DodaiosMessageRow item={notice} onDecide={vi.fn()} />);
      expect(container.firstChild).toBeNull();
      expect(container.textContent ?? "").not.toContain("###");
      expect(container.textContent ?? "").not.toContain("**");
      expect(container.textContent ?? "").not.toContain("file:///");
      cleanup();
    }

    // Reproduces the live side-thread screenshot flow where a `delegation_report`
    // notice arrives in the side session beside the lead assistant's clean reply.
    const sideNotice: NoticeItem = {
      type: "notice",
      id: "side-del-1",
      kind: SIDE_THREAD_STARTED,
      text: "Check the reasoning indicator agent.",
      agentName: "",
      agentId: "",
      status: "",
      tsMs: 1_000,
      data: { side_id: "s-del" },
      resolved: "",
    };
    const sideTurn: TurnItem = {
      type: "turn",
      id: "side-turn-del",
      provider: "antigravity",
      model: "gemini-4-neon",
      effort: "medium",
      runner: "agy-cli",
      status: "done",
      startedMs: 1_100,
      durationMs: 2_000,
      usage: null,
      liveUsage: null,
      costUsd: null,
      error: null,
      blocks: [
        { kind: "text", id: "b-reply", text: "The fix landed cleanly on `main`.", tsMs: 3_000 },
      ],
    };
    const delegationNotice: NoticeItem = {
      type: "notice",
      id: "n-26",
      kind: "delegation_report",
      text: rawDelegationWall,
      agentName: "Antigravity · Context-Aware Live Working Status Indicator",
      agentId: "",
      status: "completed",
      tsMs: 2_500,
      data: {
        turn_id: sideTurn.id,
        report: JSON.stringify({ status: "completed", report: rawDelegationWall }),
      },
      resolved: "",
    };

    const liveStore = createAgentChatStore("jarvis", "side:s-del", { voice: false });
    const { container } = render(
      <DodaiosSideAnswerRow
        item={sideNotice}
        part={{
          closing: true,
          live: [sideTurn, delegationNotice],
          texts: [sideTurn.blocks[0] as Extract<TurnItem["blocks"][number], { kind: "text" }>],
        }}
        store={liveStore}
        showTyping={false}
      />,
    );
    expect(screen.queryByTestId("dodaios-notice")).toBeNull();
    expect(container.textContent ?? "").toContain("The fix landed cleanly on main.");
    expect(container.textContent ?? "").not.toContain("###");
    expect(container.textContent ?? "").not.toContain("**");
    expect(container.textContent ?? "").not.toContain("file:///");
    expect(container.textContent ?? "").not.toContain("Root causes found");
  });

  it("renders unanswered coding_result as a single-line activity link without leaking raw text", () => {
    const codingResult: NoticeItem = {
      type: "notice",
      id: "n-cr-1",
      kind: "coding_result",
      text: "Antigravity has finished: ### Root causes\n\n**[file.ts](file:///C:/repo/file.ts)** raw log dump",
      agentName: "Antigravity · Fix Chat",
      agentId: "",
      status: "completed",
      tsMs: 4_000,
      data: {
        assignment_id: "a-1",
        thread_id: "th-123",
        report: "raw report",
      },
      resolved: "",
    };

    const { container } = render(<DodaiosMessageRow item={codingResult} onDecide={vi.fn()} />);
    expect(screen.queryByTestId("dodaios-notice")).toBeNull();
    expect(screen.getByTestId("coding-thread-activity")).toBeTruthy();
    expect(container.textContent ?? "").toContain("Antigravity · Fix Chat");
    expect(container.textContent ?? "").not.toContain("###");
    expect(container.textContent ?? "").not.toContain("**");
    expect(container.textContent ?? "").not.toContain("file:///");
    expect(container.textContent ?? "").not.toContain("raw log dump");
  });

  it("renders unknown fallback notices as compact single-line styled notices with raw Markdown stripped", () => {
    const fallbackNotice: NoticeItem = {
      type: "notice",
      id: "n-fallback-1",
      kind: "model_fallback",
      text: "### Notice Heading\n\nSwitched to **Gemini 4 Neon** after checking [config.ts](file:///C:/repo/config.ts) and `status`.\n\nSecond paragraph that must never become a giant multi-line dump in Dodaios Chat even if the payload is unusually verbose and keeps going past one hundred sixty characters.",
      agentName: "",
      agentId: "",
      status: "",
      tsMs: 6_000,
      data: {},
      resolved: "",
    };

    render(<DodaiosMessageRow item={fallbackNotice} onDecide={vi.fn()} />);
    const el = screen.getByTestId("dodaios-notice");
    const rendered = el.textContent ?? "";
    expect(rendered.length).toBeGreaterThan(0);
    expect(rendered.length).toBeLessThanOrEqual(160);
    expect(rendered).not.toContain("\n");
    expect(rendered).not.toContain("###");
    expect(rendered).not.toContain("**");
    expect(rendered).not.toContain("`");
    expect(rendered).not.toContain("file:///");
    expect(rendered).toContain("config.ts");
    expect(el.querySelector("span")?.className).toContain("truncate");
    expect(formatCompactNoticeText(fallbackNotice)).toBe(rendered);
  });

  it("renders routine society_result notices as formatted assistant bubbles rather than raw notice text", () => {
    const routineNotice: NoticeItem = {
      type: "notice",
      id: "n-routine-1",
      kind: "society_result",
      text: "Daily check finished: **all systems green**.",
      agentName: "Dodaios",
      agentId: "",
      status: "done",
      tsMs: 7_000,
      data: { source: "routine", title: "Daily check" },
      resolved: "",
    };

    render(<DodaiosMessageRow item={routineNotice} onDecide={vi.fn()} />);
    expect(screen.queryByTestId("dodaios-notice")).toBeNull();
    const prose = screen.getByTestId("dodaios-assistant-prose");
    expect(prose.querySelector("strong")?.textContent).toBe("all systems green");
  });

  it("renders a voice call_message coding-agent link as a clickable CodingAgentLink in Dodaios Chat", async () => {
    const threadId = "0930e642c3744c55bd02a1c3d41c6460";
    const threadTitle = "Wo kann ich es sehen"; // i18n-allow: concrete desktop repro title
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({
          found: true,
          session_id: threadId,
          code: "0930e6",
          title: threadTitle,
          agent: "codex",
          agent_label: "Codex",
          provider: "openai-codex",
          running: true,
        }),
      }),
    );

    const callMessageNotice: NoticeItem = {
      type: "notice",
      id: "n-call-link-1",
      kind: "call_message",
      text: `Direct link to [${threadTitle}](thread:${threadId}).`,
      agentName: "Dodaios",
      agentId: "",
      status: "",
      tsMs: 8_000,
      data: { kind: "call_message" },
      resolved: "",
    };

    expect(isSuppressedDodaiosNotice(callMessageNotice)).toBe(false);
    expect(withoutSuppressedDodaiosNotices([callMessageNotice])).toEqual([callMessageNotice]);

    render(<DodaiosMessageRow item={callMessageNotice} onDecide={vi.fn()} />);
    const linkBtn = await screen.findByTestId("coding-agent-link");
    expect(linkBtn.tagName).toBe("BUTTON");
    expect(linkBtn.textContent).toContain(threadTitle);
    await waitFor(() => {
      expect(linkBtn.getAttribute("title")).toContain(threadTitle);
    });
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

describe("DodaiosChatView opening layout", () => {
  it("keeps the composer anchored at the bottom without the centered greeting while opening", async () => {
    const { DodaiosChatView } = await import("./DodaiosChatView");
    const { useAgentChatStore } = await import("@/store/agentChat");
    const prev = useAgentChatStore.getState();
    useAgentChatStore.setState({
      activeSessionId: "s-lead",
      opening: true,
      timeline: { ...prev.timeline, items: [] },
      recent: undefined,
      loadCatalog: vi.fn().mockResolvedValue(undefined),
      loadSessions: vi.fn().mockResolvedValue(undefined),
    });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    try {
      render(
        <QueryClientProvider client={qc}>
          <DodaiosChatView compact />
        </QueryClientProvider>,
      );
      const root = screen.getByTestId("dodaios-chat-view");
      expect(root.dataset.empty).toBe("false");
      expect(root.dataset.opening).toBe("true");
      expect(screen.queryByTestId("home-greeting")).toBeNull();
      expect(screen.getByTestId("dodaios-composer")).toBeTruthy();

      // The first history frame can arrive after the person started typing.
      const input = screen.getByTestId("dodaios-composer-input") as HTMLTextAreaElement;
      fireEvent.change(input, { target: { value: "Keep my unsent draft" } });
      input.setSelectionRange(5, 7);
      act(() => useAgentChatStore.setState({ opening: false }));
      expect(root.dataset.empty).toBe("true");
      expect(screen.getByTestId("dodaios-composer-input")).toBe(input);
      expect(input.value).toBe("Keep my unsent draft");
      expect([input.selectionStart, input.selectionEnd]).toEqual([5, 7]);

      act(() => useAgentChatStore.setState({ opening: true }));
      expect(root.dataset.empty).toBe("false");
      expect(screen.getByTestId("dodaios-composer-input")).toBe(input);
      expect(input.value).toBe("Keep my unsent draft");
      act(() => useAgentChatStore.setState({ activeSessionId: "different-thread" }));
      expect((screen.getByTestId("dodaios-composer-input") as HTMLTextAreaElement).value).toBe("");
    } finally {
      useAgentChatStore.setState({
        activeSessionId: prev.activeSessionId,
        opening: prev.opening,
        timeline: prev.timeline,
        recent: prev.recent,
        loadCatalog: prev.loadCatalog,
        loadSessions: prev.loadSessions,
      });
    }
  });
});

describe("a turn without an answer on the front page", () => {
  const turn = (over: Partial<TurnItem>): TurnItem => ({
    type: "turn", id: "t", provider: "claude-api", model: "", effort: "", runner: "brain", status: "error", blocks: [],
    startedMs: 1, durationMs: 2, usage: null, liveUsage: null, costUsd: null,
    error: "No API key is set for this model. Add one in Settings and send again.", ...over,
  });
  const text = { kind: "text" as const, id: "a", text: "On it." };

  it("says why, and offers to send the message again and to connect a provider", () => {
    const onRetry = vi.fn();
    render(<DodaiosMessageRow item={turn({})} onDecide={vi.fn()} onRetry={onRetry} />);
    expect(screen.getByRole("alert")).toBeTruthy();
    fireEvent.click(screen.getByTestId("turn-retry"));
    expect(onRetry).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("turn-connect")).toBeTruthy();
  });

  it("does not call a turn failed that still runs or that answered", () => {
    const view = render(<DodaiosMessageRow item={turn({ status: "running", blocks: [text] })} onDecide={vi.fn()} />);
    expect(screen.queryByRole("alert")).toBeNull();
    view.rerender(<DodaiosMessageRow item={turn({ status: "done", blocks: [text] })} onDecide={vi.fn()} />);
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
