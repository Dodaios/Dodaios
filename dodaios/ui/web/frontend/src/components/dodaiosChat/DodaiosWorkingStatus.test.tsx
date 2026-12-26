import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  EMPTY_TIMELINE, reduceEvent, runningTurn, type ToolBlock, type TurnItem,
} from "@/components/agentchat/reduce";
import { WORK_ACT_INTERVAL_MS } from "@/components/pets/petWorking";
import { DodaiosWorkingStatus } from "./DodaiosWorkingStatus";

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function action(callId: string, caption?: string, turnId = "turn"): TurnItem {
  const started = reduceEvent(EMPTY_TIMELINE, {
    kind: "turn_started", payload: { turn_id: turnId }, seq: 1, ts_ms: 10,
  });
  return runningTurn(reduceEvent(started, {
    kind: "tool_call", seq: 2, ts_ms: 20,
    payload: {
      turn_id: turnId, call_id: callId, name: "read_file",
      input: { token: "hidden" }, progress_caption: caption,
    },
  }))!;
}

const label = () => screen.getByTestId("dodaios-working-label").textContent;
const sprite = () => screen.getByTestId("pet-sprite");
const advance = (ms: number) => act(() => vi.advanceTimersByTime(ms));

describe("the live chat bar", () => {
  it("animates immediately without a pets request or invented copy", () => {
    const { rerender } = render(<DodaiosWorkingStatus />);
    const cell = screen.getByTestId("pet-sprite-cell");
    const start = cell.style.transform;
    expect(cell.style.backgroundImage).toContain("data:image/png");
    advance(300);
    expect(cell.style.transform).not.toBe(start);
    expect(label()).toBe("");
    const turn = action("a");
    turn.blocks.push(
      { kind: "reasoning", id: "x", text: "**Private heading**", live: true, startedMs: 1, durationMs: null },
      { kind: "text", id: "fast-ack-1", text: "Public acknowledgement" },
    );
    rerender(<DodaiosWorkingStatus turn={turn} />);
    advance(9000);
    expect(label()).toBe("");
    expect(screen.getByTestId("pet-sprite-cell")).toBe(cell);
  });

  it.each(["Mails durchsuchen", "Check train fares", "予定を確認", "Réviser le budget"])(
    "preserves the model's language and keeps a fast call visible across the following pause: %s", (text) => {
      const turn = action("a", text);
      const tl = reduceEvent({ ...EMPTY_TIMELINE, items: [turn] }, {
        kind: "tool_result", seq: 3, ts_ms: 32,
        payload: { turn_id: turn.id, call_id: "a", output: "secret log" },
      });
      render(<DodaiosWorkingStatus turn={runningTurn(tl)!} />);
      expect(label()).toBe(text);
      advance(1200);
      expect(label()).toBe(text);
      advance(15000);
      expect(label()).toBe(text);
    },
  );

  it("starts with a dedicated model caption and keeps it through tools, pauses and commentary", () => {
    let tl = reduceEvent(EMPTY_TIMELINE, {
      kind: "turn_started", payload: { turn_id: "t" }, seq: 1, ts_ms: 10,
    });
    const view = render(<DodaiosWorkingStatus turn={runningTurn(tl)!} />);
    const initial = sprite();
    const send = (kind: string, payload: Record<string, unknown>) => {
      tl = reduceEvent(tl, { kind, payload: { turn_id: "t", ...payload }, seq: tl.lastSeq + 1, ts_ms: 20 });
      view.rerender(<DodaiosWorkingStatus turn={tl.items[0] as TurnItem} />);
      advance(1600);
    };
    send("assistant_text", { message_id: "ack", fast_ack: true, text: "On it.", progress_caption: "Check calendar" });
    expect(label()).toBe("Check calendar");
    advance(55000);
    expect(label()).toBe("Check calendar");
    send("assistant_text", { message_id: "step", phase: "commentary", text: "Update", progress_caption: "Compare rooms" });
    expect(label()).toBe("Compare rooms");
    send("tool_call", { call_id: "a", name: "lookup", progress_caption: "Read bookings" });
    send("tool_result", { call_id: "a", output: "private" });
    send("tool_call", { call_id: "b", name: "lookup" });
    send("assistant_text", { message_id: "late", fast_ack: true, text: "Late", progress_caption: "Check calendar" });
    send("assistant_text", { message_id: "c", phase: "commentary", text: "Public update" });
    advance(60000);
    expect(label()).toBe("Read bookings");
    expect(sprite()).toBe(initial);
    send("turn_finished", { status: "done", duration_ms: 180000 });
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("keeps the sprite across active turns and replaces it with a private wait count when idle", () => {
    const { rerender } = render(<DodaiosWorkingStatus turn={action("a", "Read notes")} />);
    const first = sprite();
    advance(200);
    rerender(<DodaiosWorkingStatus turn={action("b", "Look up fares")} />);
    advance(200);
    rerender(<DodaiosWorkingStatus turn={action("c", "Compare trains")} />);
    expect(label()).toBe("Read notes");
    advance(1050);
    expect(label()).toBe("Compare trains");
    rerender(<DodaiosWorkingStatus turn={action("x", undefined, "side")} />);
    expect(label()).toBe("");
    expect(sprite()).toBe(first);
    rerender(<DodaiosWorkingStatus waitingAgents={[{ id: "a", name: "Private project" }]} />);
    expect(screen.getByRole("status").textContent).toBe("Waiting for agents (1)");
    expect(screen.queryByTestId("pet-sprite")).toBeNull();
  });

  it("rejects malformed or masked copy and tool failures", () => {
    for (const value of ["[credential KEY]", "file:///local", "foo_bar", "A".repeat(33)]) {
      expect((action("a", value).blocks[0] as ToolBlock).progressCaption).toBeUndefined();
    }
    const turn = action("x", "Read notes");
    (turn.blocks[0] as ToolBlock).isError = true;
    render(<DodaiosWorkingStatus turn={turn} />);
    expect(label()).toBe("");
  });

  it("keeps the same cell across a complete reading act and back", () => {
    render(<DodaiosWorkingStatus turn={action("a", "Check schedule")} />);
    const cell = screen.getByTestId("pet-sprite-cell");
    const sheet = cell.style.backgroundImage;
    advance(WORK_ACT_INTERVAL_MS);
    expect(sprite().dataset.act).toBe("work_read");
    expect(cell.style.backgroundImage).not.toBe(sheet);
    advance(1800);
    expect(sprite().dataset.act).toBeUndefined();
    expect(cell.style.backgroundImage).toBe(sheet);
    expect(screen.getByTestId("pet-sprite-cell")).toBe(cell);
  });
});
