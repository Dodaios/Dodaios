import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EMPTY_TIMELINE, reduceEvents } from "@/components/agentchat/reduce";
import type { AgentChatEvent } from "@/lib/agentChatApi";
import { resetTimeLabel } from "@/components/agentchat/turnError";
import { threadActivity, threadRowState } from "./threadModel";
import { ThreadTimeline } from "./ThreadTimeline";

const NOW = new Date("2026-12-25T10:00:00Z").getTime();
const RESET = NOW + 2 * 3600_000;
const label = (ms: number) => resetTimeLabel(new Date(ms).toISOString(), new Date(NOW))!;

const event = (seq: number, kind: string, payload: Record<string, unknown>): AgentChatEvent =>
  ({ seq, ts_ms: NOW, kind, payload }) as AgentChatEvent;
const limited = (resets: number | null = RESET / 1000) => [
  event(1, "user_message", { text: "fix it" }),
  event(2, "turn_started", { turn_id: "t1", provider: "claude-api" }),
  event(3, "turn_finished", { turn_id: "t1", status: "error", duration_ms: 5, error: "usage limit", usage_limit: { resets_at: resets } }),
];
const show = (events: AgentChatEvent[], sessionId = "s1") =>
  <ThreadTimeline items={reduceEvents(EMPTY_TIMELINE, events).items} sessionId={sessionId} bottomInset={0} />;

const calls: unknown[] = [];
let answer = 200;
beforeEach(() => {
  vi.useFakeTimers({ now: NOW, toFake: ["Date", "setTimeout", "clearTimeout"] });
  calls.length = 0;
  answer = 200;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (!String(url).endsWith("/limit-resume")) return new Response("{}", { status: 404 });
    calls.push([url, JSON.parse(String(init?.body))]);
    return new Response("{}", { status: answer });
  }));
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("a thread a usage limit stopped", () => {
  it("offers to go on at the reset, then shows the wait from the thread's events and calls it off", async () => {
    const view = render(show(limited()));
    fireEvent.click(screen.getByRole("button", { name: `Continue at ${label(RESET)}` }));
    await act(async () => undefined);
    expect(calls).toEqual([["/api/agent-chat/sessions/s1/limit-resume", { operation: "schedule", turn_id: "t1" }]]);

    const waiting = [...limited(), event(4, "limit_resume", { turn_id: "t1", state: "scheduled", at_ms: RESET + 30_000 })];
    view.rerender(show(waiting));
    expect(screen.getByRole("status").textContent).toBe(`Continues by itself at ${label(RESET)}`);
    fireEvent.click(screen.getByRole("button", { name: "Don't continue" }));
    await act(async () => undefined);
    expect(calls[1]).toEqual(["/api/agent-chat/sessions/s1/limit-resume", { operation: "cancel", turn_id: "t1" }]);

    view.rerender(show([...waiting, event(5, "limit_resume", { turn_id: "t1", state: "cancelled" })]));
    expect(screen.getByRole("button", { name: `Continue at ${label(RESET)}` })).toBeTruthy();
  });

  it("offers to go on at once when the reset passes while the thread is open", () => {
    render(show(limited()));
    act(() => { vi.advanceTimersByTime(RESET - NOW + 2000); });
    expect(screen.getByRole("button", { name: "Continue now" })).toBeTruthy();
  });

  it("says so when the thread has moved on", async () => {
    answer = 409;
    render(show(limited()));
    fireEvent.click(screen.getByRole("button", { name: /Continue at/ }));
    await act(async () => undefined);
    expect(screen.getByText("That did not work. Try again.")).toBeTruthy();
  });

  it("offers nothing without a reset time, on an earlier turn or in a sub-agent's conversation", () => {
    const view = render(show(limited(null)));
    expect(screen.queryByTestId("limit-resume")).toBeNull();
    view.rerender(show([...limited(), event(4, "turn_started", { turn_id: "t2" })]));
    expect(screen.queryByTestId("limit-resume")).toBeNull();
    view.rerender(show(limited(), "agent:[]"));
    expect(screen.queryByTestId("limit-resume")).toBeNull();
  });

  it("draws a quiet line where it went on, not a message nobody typed", () => {
    const wentOn = [...limited(), event(4, "limit_resume", { turn_id: "t1", state: "started" }),
      event(5, "user_message", { text: "Continue where you stopped.", typed: "fix it", origin: "background" }),
      event(6, "turn_started", { turn_id: "t2" })];
    const view = render(show(wentOn));
    expect(screen.getAllByTestId("thread-user-message")).toHaveLength(1);
    expect(screen.getByTestId("thread-continued").textContent).toBe("The limit has reset. Continued by itself.");

    // An approved call continues in the background too, and it is not about the limit.
    view.rerender(show([...wentOn, event(7, "turn_finished", { turn_id: "t2", status: "done" }),
      event(8, "user_message", { text: "[The person approved it]", typed: "Send the mail", origin: "background" })]));
    expect(screen.getAllByTestId("thread-continued")).toHaveLength(1);
    expect(screen.getAllByTestId("thread-user-message")[1].textContent).toContain("Send the mail");
  });

  it("waits on the board and rests in the sidebar", () => {
    const session = { session_id: "s1", running: false, needs: "" as const, outcome: "error", resumes_ms: RESET, updated_ms: 1 };
    expect(threadActivity(session, {}, null)).toBe("resumes");
    expect(threadRowState(session, {}, null)).toBe("idle");
    expect(threadActivity({ ...session, needs: "failed", resumes_ms: 0 }, {}, null)).toBe("failed");
  });
});
