import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { openPaneSocket } from "./paneSocket";
import { resetConnectBudgetForTests } from "../../lib/connectBudget";

/*
 * A pane set up on another computer waits on "not yet" (4503) while its
 * folder is copied there. A copy of minutes pushes it to the half-minute knock,
 * so the server's announcement that the workspace is ready has to pull that
 * knock forward: without it the agent started up to thirty seconds after the
 * copy was done.
 */

class MockWebSocket {
  static OPEN = 1;
  static CLOSED = 3;
  static last: MockWebSocket | null = null;
  static opened: MockWebSocket[] = [];

  readyState = MockWebSocket.OPEN;
  url: string;
  private listeners: Record<string, Array<(ev: unknown) => void>> = {};

  constructor(url: string) {
    this.url = url;
    MockWebSocket.last = this;
    MockWebSocket.opened.push(this);
  }

  addEventListener(type: string, fn: (ev: never) => void) {
    (this.listeners[type] ??= []).push(fn as (ev: unknown) => void);
  }

  send = vi.fn();

  close = vi.fn(() => {
    this.readyState = MockWebSocket.CLOSED;
  });

  fire(type: string, ev: unknown = {}) {
    (this.listeners[type] ?? []).forEach((fn) => fn(ev));
  }

  dropped(code: number) {
    this.readyState = MockWebSocket.CLOSED;
    this.fire("close", { code });
  }
}

function handlers() {
  return {
    onOpen: vi.fn(),
    onOutput: vi.fn(),
    onReplay: vi.fn(),
    onReady: vi.fn(),
    onExit: vi.fn(),
    onTrouble: vi.fn(),
    onPrompt: vi.fn(),
  };
}

function announce(detail: Record<string, unknown>) {
  window.dispatchEvent(new CustomEvent("jarvis:agentic-ide-changed", { detail }));
}

/** Knock until the pane has settled into the slow, half-minute schedule. */
async function waitOutTheFastKnocks() {
  for (let i = 0; i < 10; i += 1) {
    MockWebSocket.last!.dropped(4503);
    await vi.advanceTimersByTimeAsync(30_000);
  }
  MockWebSocket.last!.dropped(4503);
}

describe("openPaneSocket while its folder travels to another computer", () => {
  const originalWs = globalThis.WebSocket;

  beforeEach(() => {
    (globalThis as unknown as { WebSocket: unknown }).WebSocket = MockWebSocket;
    (window as unknown as { location: unknown }).location = {
      protocol: "http:",
      host: "localhost:5173",
    };
    MockWebSocket.last = null;
    MockWebSocket.opened = [];
    vi.useFakeTimers();
    vi.spyOn(Math, "random").mockReturnValue(0.5);
    resetConnectBudgetForTests();
  });

  afterEach(() => {
    vi.useRealTimers();
    (globalThis as unknown as { WebSocket: unknown }).WebSocket = originalWs;
  });

  it("tries again at once when the server announces its workspace", async () => {
    const socket = openPaneSocket({ name: "T1", cols: 80, rows: 24, workspaceId: "w1" }, handlers());
    await waitOutTheFastKnocks();
    const spent = MockWebSocket.opened.length;

    announce({ session_id: "w1", reason: "placed" });

    await vi.advanceTimersByTimeAsync(200);
    expect(MockWebSocket.opened.length).toBe(spent + 1);
    socket.close();
  });

  it("ignores another workspace's news and a pane's own request to re-read", async () => {
    const socket = openPaneSocket({ name: "T1", cols: 80, rows: 24, workspaceId: "w1" }, handlers());
    await waitOutTheFastKnocks();
    const spent = MockWebSocket.opened.length;

    announce({ session_id: "w2", reason: "placed" });
    announce({ reason: "waited-out" });

    await vi.advanceTimersByTimeAsync(1_000);
    expect(MockWebSocket.opened.length).toBe(spent);
    socket.close();
  });

  it("leaves a connected pane alone, and stops listening once closed", async () => {
    const cb = handlers();
    const socket = openPaneSocket({ name: "T1", cols: 80, rows: 24, workspaceId: "w1" }, cb);
    MockWebSocket.last!.fire("open");
    const connected = MockWebSocket.opened.length;

    announce({ session_id: "w1", reason: "placed" });
    await vi.advanceTimersByTimeAsync(1_000);
    expect(MockWebSocket.opened.length).toBe(connected);

    MockWebSocket.last!.dropped(4503);
    socket.close();
    const closed = MockWebSocket.opened.length;
    announce({ session_id: "w1", reason: "placed" });
    await vi.advanceTimersByTimeAsync(60_000);
    expect(MockWebSocket.opened.length).toBe(closed);
  });
});
