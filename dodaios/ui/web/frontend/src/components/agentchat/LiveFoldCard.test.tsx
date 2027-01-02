import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LiveFoldCard, summarizeTurnWork } from "./LiveFoldCard";
import { MessageTopicContextMenu } from "./MessageTopicContextMenu";
import { resolveThreadStatusDot } from "@/components/layout/threadStatusDot";
import type { TurnItem } from "./reduce";

function makeTurn(status: TurnItem["status"]): TurnItem {
  return {
    type: "turn",
    id: "turn-99",
    provider: "openai",
    model: "gpt-test",
    effort: "medium",
    runner: "api",
    status,
    startedMs: 1_000,
    durationMs: status === "running" ? null : 4_200,
    usage: null,
    liveUsage: null,
    costUsd: null,
    error: null,
    blocks: [
      {
        kind: "tool",
        callId: "c1",
        name: "read_file",
        input: { path: "src/app.ts" },
        output: "contents",
        isError: false,
        durationMs: 120,
        approval: null,
        startedMs: 1_050,
      },
      {
        kind: "tool",
        callId: "c2",
        name: "edit_file",
        input: { file_path: "src/components/Chat.tsx" },
        output: status === "running" ? null : "ok",
        isError: false,
        durationMs: status === "running" ? null : 200,
        approval: null,
        startedMs: 1_200,
      },
      {
        kind: "tool",
        callId: "c3",
        name: "write_file",
        input: { target_file: "src/utils/helper.ts" },
        output: "ok",
        isError: false,
        durationMs: 90,
        approval: null,
        startedMs: 1_300,
      },
    ],
  };
}

describe("LiveFoldCard", () => {
  afterEach(() => {
    cleanup();
  });

  it("summarizes tool calls and unique edited files across tool naming conventions", () => {
    const summary = summarizeTurnWork(makeTurn("done"));
    expect(summary.totalTools).toBe(3);
    expect(summary.runningTools).toBe(0);
    expect(summary.editedFiles).toEqual(["src/components/Chat.tsx", "src/utils/helper.ts"]);
  });

  it("does not count an unanswered call from a switched runner as active", () => {
    const turn = makeTurn("running");
    const pending = turn.blocks[1];
    if (pending.kind !== "tool") throw new Error("expected tool block");
    turn.blocks[1] = { ...pending, abandonedMs: 3000 };
    const summary = summarizeTurnWork(turn);
    expect(summary.runningTools).toBe(0);
    expect(summary.toolSteps[1].status).not.toBe("running");
  });

  it("collapses and expands live work and edited files cleanly", () => {
    render(<LiveFoldCard turn={makeTurn("running")} />);
    expect(screen.getByTestId("live-fold-card")).toBeTruthy();
    expect(screen.getByTestId("live-fold-tool-count").textContent).toContain("3");
    expect(screen.getByTestId("live-fold-file-count").textContent).toContain("2");
    expect(screen.queryByTestId("live-fold-body")).toBeNull();

    fireEvent.click(screen.getByTestId("live-fold-toggle"));
    const body = screen.getByTestId("live-fold-body");
    expect(body.textContent).toContain("Chat.tsx");
    expect(body.textContent).toContain("helper.ts");
  });

  it("returns null for turns without tools or file edits", () => {
    const emptyTurn: TurnItem = { ...makeTurn("done"), blocks: [] };
    const { container } = render(<LiveFoldCard turn={emptyTurn} />);
    expect(container.innerHTML).toBe("");
  });
});

describe("threadStatusDot & MessageTopicContextMenu", () => {
  afterEach(() => {
    cleanup();
  });

  it("resolves orange dot for running and green dot for unread replies", () => {
    const running = resolveThreadStatusDot({ running: true, hasUnreadReply: true });
    expect(running?.kind).toBe("running");
    expect(running?.dotClass).toContain("bg-orange-500");

    const unread = resolveThreadStatusDot({ running: false, hasUnreadReply: true });
    expect(unread?.kind).toBe("unread");
    expect(unread?.dotClass).toContain("bg-emerald-500");

    expect(resolveThreadStatusDot({ running: false, hasUnreadReply: false })).toBeNull();
  });

  it("reassigns a message topic from the right-click context menu", () => {
    const onAssign = vi.fn();
    const onClose = vi.fn();
    render(
      <MessageTopicContextMenu
        x={120}
        y={240}
        turnId="turn-7"
        topics={[
          { topic_id: "t1", session_id: "s1", name: "Backend", provider: "", model: "", created_ms: 1, updated_ms: 1, turn_count: 1 },
          { topic_id: "t2", session_id: "s1", name: "Frontend", provider: "", model: "", created_ms: 2, updated_ms: 2, turn_count: 0 },
        ]}
        assignedTopicId="t1"
        onAssign={onAssign}
        onClose={onClose}
      />,
    );

    fireEvent.click(screen.getByTestId("topic-context-option-t2"));
    expect(onAssign).toHaveBeenCalledWith("turn-7", "t2");
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
