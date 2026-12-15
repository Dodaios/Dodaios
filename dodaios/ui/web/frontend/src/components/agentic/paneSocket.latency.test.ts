/**
 * How soon a pane's socket opens, at the sizes the grid really has.
 *
 * The other pane-socket tests drive one socket by hand. These put a whole grid
 * against a fake backend that answers every handshake on its own after a
 * round trip, because what made panes slow only shows up between panes: a
 * shared connect budget, a ticket every pane learned it needed separately, a
 * sibling that got in while the others kept waiting. Timers are fake and the
 * assertions are about order and counts, not about how fast this machine is.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { openPaneSocket, type PaneSocket } from "./paneSocket";
import {
  BURST,
  CONNECTS_PER_SECOND,
  MIN_BACKOFF_MS,
  resetConnectBudgetForTests,
} from "../../lib/connectBudget";
import { handshakeNeedsTicket, rememberHandshakeNeedsTicket } from "@/lib/ws";

/** One local round trip, in ms. */
const RTT = 3;

type Answer = "let-in" | number;

/** The backend: decides each handshake, after a round trip. */
let answer: (socket: FakeSocket) => Answer = () => "let-in";
let ticketRequests = 0;

class FakeSocket {
  static OPEN = 1;
  static CLOSED = 3;
  static all: FakeSocket[] = [];

  readyState = 0;
  readonly url: string;
  readonly pane: string;
  readonly ticket: boolean;
  private listeners: Record<string, Array<(ev: unknown) => void>> = {};

  constructor(url: string) {
    this.url = url;
    this.pane = decodeURIComponent(url.split("/pty/")[1].split("?")[0]);
    this.ticket = url.includes("ticket=");
    FakeSocket.all.push(this);
    setTimeout(() => this.handshake(), RTT);
  }

  addEventListener(type: string, fn: (ev: never) => void) {
    (this.listeners[type] ??= []).push(fn as (ev: unknown) => void);
  }

  send = () => undefined;

  close = () => {
    this.readyState = FakeSocket.CLOSED;
  };

  private fire(type: string, ev: unknown = {}) {
    (this.listeners[type] ?? []).forEach((fn) => fn(ev));
  }

  private handshake() {
    if (this.readyState === FakeSocket.CLOSED) return;
    const verdict = answer(this);
    if (verdict === 1006) {
      // Nobody there: the handshake never completes.
      this.readyState = FakeSocket.CLOSED;
      this.fire("close", { code: 1006 });
      return;
    }
    // The server accepts first and then gives its verdict, which is what makes
    // 4401/4503 readable at all.
    this.readyState = FakeSocket.OPEN;
    this.fire("open");
    if (verdict === "let-in") {
      this.fire("message", { data: JSON.stringify({ t: "ready", resumed: false, reattached: true }) });
      return;
    }
    this.readyState = FakeSocket.CLOSED;
    this.fire("close", { code: verdict });
  }

  /** The backend went away under an open socket. */
  lost() {
    this.readyState = FakeSocket.CLOSED;
    this.fire("close", { code: 1006 });
  }
}

/** A pane plus when (in fake ms) it was let in, if it was. */
type Pane = { name: string; socket: PaneSocket; readyAt: number | null };

function openPane(
  name: string,
  options: { workspaceId?: string; onScreen?: () => boolean } = {},
): Pane {
  const pane: Pane = { name, socket: null as unknown as PaneSocket, readyAt: null };
  pane.socket = openPaneSocket(
    { name, cols: 80, rows: 24, workspaceId: options.workspaceId ?? "ide_one", onScreen: options.onScreen },
    {
      onOutput: () => undefined,
      onReplay: () => undefined,
      onReady: () => {
        pane.readyAt = Date.now();
      },
      onExit: () => undefined,
      onTrouble: () => undefined,
    },
  );
  return pane;
}

const socketsOf = (name: string) => FakeSocket.all.filter((s) => s.pane === name);

describe("pane socket latency", () => {
  const originalWs = globalThis.WebSocket;
  const originalFetch = globalThis.fetch;
  let panes: Pane[] = [];

  beforeEach(() => {
    vi.useFakeTimers();
    (globalThis as unknown as { WebSocket: unknown }).WebSocket = FakeSocket;
    (window as unknown as { location: unknown }).location = { protocol: "http:", host: "localhost:5173" };
    FakeSocket.all = [];
    ticketRequests = 0;
    answer = () => "let-in";
    panes = [];
    (globalThis as unknown as { fetch: unknown }).fetch = vi.fn(async () => {
      ticketRequests += 1;
      await new Promise((resolve) => setTimeout(resolve, RTT));
      return { ok: true, json: async () => ({ ticket: `one-time-${ticketRequests}` }) };
    });
    // Jitter pinned to its middle: the spread is `connectBudget.test.ts`'s
    // subject, and a fixed draw makes every order below deterministic.
    vi.spyOn(Math, "random").mockReturnValue(0.5);
    resetConnectBudgetForTests();
    rememberHandshakeNeedsTicket(false);
  });

  afterEach(() => {
    panes.forEach((pane) => pane.socket.close());
    vi.restoreAllMocks();
    vi.useRealTimers();
    (globalThis as unknown as { WebSocket: unknown }).WebSocket = originalWs;
    (globalThis as unknown as { fetch: unknown }).fetch = originalFetch;
  });

  it("connects a fresh grid of 16 at once, without waiting in the budget", async () => {
    panes = Array.from({ length: 16 }, (_, i) => openPane(`T${i + 1}`, { onScreen: () => true }));

    // Two round trips at most: nothing is jittered or paced on a first connect.
    await vi.advanceTimersByTimeAsync(2 * RTT);

    expect(panes.every((pane) => pane.readyAt !== null)).toBe(true);
    expect(FakeSocket.all).toHaveLength(16);
    expect(ticketRequests).toBe(0);
  });

  it("brings the ticket on the first attempt once the engine is known to withhold the cookie", async () => {
    // WebKit (macOS and Linux desktop): every cookie-only handshake is refused.
    // The app's own socket finds that out first, at boot.
    answer = (socket) => (socket.ticket ? "let-in" : 4401);
    rememberHandshakeNeedsTicket(true);

    panes = Array.from({ length: 16 }, (_, i) => openPane(`T${i + 1}`, { onScreen: () => true }));
    await vi.advanceTimersByTimeAsync(3 * RTT);

    expect(panes.every((pane) => pane.readyAt !== null)).toBe(true);
    // One ticket and one socket per pane — no handshake made only to be refused.
    expect(ticketRequests).toBe(16);
    expect(FakeSocket.all).toHaveLength(16);
    expect(FakeSocket.all.every((socket) => socket.ticket)).toBe(true);
  });

  it("finds out about the engine itself and still connects a fresh grid at once", async () => {
    answer = (socket) => (socket.ticket ? "let-in" : 4401);

    panes = Array.from({ length: 16 }, (_, i) => openPane(`T${i + 1}`, { onScreen: () => true }));
    // Refusal, ticket, ticketed handshake: three round trips and no budget.
    // Paced by the budget instead, half of these panes would still be waiting
    // a second from now (16 panes against a burst of 8).
    await vi.advanceTimersByTimeAsync(4 * RTT);

    expect(panes.every((pane) => pane.readyAt !== null)).toBe(true);
    expect(handshakeNeedsTicket()).toBe(true);

    // Learned for the page: the next pane brings its ticket the first time.
    const next = openPane("T17", { onScreen: () => true });
    panes.push(next);
    await vi.advanceTimersByTimeAsync(3 * RTT);
    expect(socketsOf("T17")).toHaveLength(1);
    expect(socketsOf("T17")[0].ticket).toBe(true);
  });

  it("reconnects the grid on screen ahead of panes kept warm behind it", async () => {
    const hidden = Array.from({ length: 30 }, (_, i) => openPane(`H${i + 1}`, { workspaceId: "ide_warm" }));
    const shown = Array.from({ length: 4 }, (_, i) =>
      openPane(`S${i + 1}`, { workspaceId: "ide_front", onScreen: () => true }),
    );
    panes = [...hidden, ...shown];
    await vi.advanceTimersByTimeAsync(2 * RTT);
    expect(panes.every((pane) => pane.readyAt !== null)).toBe(true);

    // The backend restarts. Every socket goes at once, and every pane queues a
    // reconnect in the same shared budget.
    const live = [...FakeSocket.all];
    FakeSocket.all = [];
    resetConnectBudgetForTests();
    live.forEach((socket) => socket.lost());
    await vi.advanceTimersByTimeAsync(30_000);

    // The first BURST went to whoever's delay ended first; after that the line
    // formed, and the panes on screen were at the front of it — not behind the
    // thirty nobody can see.
    const order = FakeSocket.all.map((socket) => socket.pane);
    expect(order).toHaveLength(34);
    const queued = order.slice(BURST);
    expect(queued.slice(0, 4).sort()).toEqual(["S1", "S2", "S3", "S4"]);
  });

  it("asks whether a pane is on screen at its turn, not when it joined the line", async () => {
    let front = false;
    const hidden = Array.from({ length: 12 }, (_, i) => openPane(`H${i + 1}`, { workspaceId: "ide_warm" }));
    const switchedTo = openPane("W1", { workspaceId: "ide_back", onScreen: () => front });
    panes = [...hidden, switchedTo];
    await vi.advanceTimersByTimeAsync(2 * RTT);

    const live = [...FakeSocket.all];
    FakeSocket.all = [];
    resetConnectBudgetForTests();
    live.forEach((socket) => socket.lost());
    // Every delay has ended (a pinned draw puts them all at 250 ms), the burst
    // is spent and the rest are in line; now the user switches to W1's
    // workspace, before the next token frees.
    await vi.advanceTimersByTimeAsync(300);
    front = true;
    await vi.advanceTimersByTimeAsync(30_000);

    const queued = FakeSocket.all.map((socket) => socket.pane).slice(BURST);
    expect(queued[0]).toBe("W1");
  });

  it("does not let more through per second because panes are on screen", async () => {
    // BUG-215: the budget is a ceiling, and going first must not widen it.
    panes = Array.from({ length: 40 }, (_, i) => openPane(`T${i + 1}`, { onScreen: () => true }));
    await vi.advanceTimersByTimeAsync(2 * RTT);

    const live = [...FakeSocket.all];
    FakeSocket.all = [];
    resetConnectBudgetForTests();
    answer = () => 1006;
    live.forEach((socket) => socket.lost());
    await vi.advanceTimersByTimeAsync(1_000);

    expect(FakeSocket.all.length).toBeLessThanOrEqual(BURST + CONNECTS_PER_SECOND + 1);
  });

  it("follows a sibling that got in instead of sitting out its own wait for 'not yet'", async () => {
    // A restart: the workspace is not open yet, and the pane backs off until
    // it is knocking only every half minute.
    answer = () => 4503;
    const waiting = openPane("T1", { workspaceId: "ide_one" });
    const otherWorkspace = openPane("U1", { workspaceId: "ide_two" });
    panes = [waiting, otherWorkspace];
    await vi.advanceTimersByTimeAsync(120_000);
    const t1Before = socketsOf("T1").length;
    const u1Before = socketsOf("U1").length;

    // The workspace opens; a second pane of it connects and is let in.
    answer = (socket) => (socket.pane === "U1" ? 4503 : "let-in");
    const sibling = openPane("T2", { workspaceId: "ide_one" });
    panes.push(sibling);
    await vi.advanceTimersByTimeAsync(2 * RTT);
    expect(sibling.readyAt).not.toBeNull();

    // T1 follows within the fast window, not at its next half-minute knock.
    await vi.advanceTimersByTimeAsync(MIN_BACKOFF_MS);
    expect(socketsOf("T1").length).toBe(t1Before + 1);
    expect(waiting.readyAt).not.toBeNull();
    // "Not yet" is about one workspace: a pane of another one keeps waiting.
    expect(socketsOf("U1").length).toBe(u1Before);
  });

  it("lets any pane that gets in end a wait on a lost connection", async () => {
    answer = () => 1006;
    const lost = openPane("T1", { workspaceId: "ide_warm" });
    panes = [lost];
    await vi.advanceTimersByTimeAsync(240_000);
    const before = socketsOf("T1").length;

    // The backend is back; a pane in ANOTHER workspace proves it.
    answer = () => "let-in";
    const elsewhere = openPane("U1", { workspaceId: "ide_front" });
    panes.push(elsewhere);
    await vi.advanceTimersByTimeAsync(2 * RTT + MIN_BACKOFF_MS);

    expect(socketsOf("T1").length).toBe(before + 1);
    expect(lost.readyAt).not.toBeNull();
  });

  it("brings a warm workspace's panes back when it is switched to", async () => {
    // A workspace kept warm in the background lost its panes' connections a
    // while ago; they are down to one knock every half minute. Switching to it
    // is announced by the server ("activated"), and that is the moment.
    answer = () => 1006;
    const warm = Array.from({ length: 4 }, (_, i) => openPane(`T${i + 1}`, { workspaceId: "ide_warm" }));
    panes = warm;
    await vi.advanceTimersByTimeAsync(240_000);
    answer = () => "let-in";

    window.dispatchEvent(
      new CustomEvent("jarvis:agentic-ide-changed", {
        detail: { session_id: "ide_warm", reason: "activated" },
      }),
    );
    await vi.advanceTimersByTimeAsync(MIN_BACKOFF_MS);

    expect(warm.every((pane) => pane.readyAt !== null)).toBe(true);
  });
});
