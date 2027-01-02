import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useCodingMode } from "./useCodingMode";

const events = vi.hoisted(() => ({ setCodingMode: vi.fn() }));
vi.mock("@/store/events", () => ({
  useEventStore: (select: (value: unknown) => unknown) => select({ setCodingMode: events.setCodingMode, activeSection: "chats" }),
}));

// Counted at the network: the hook loads its API client on demand.
const reads = vi.fn();
function Probe() {
  useCodingMode();
  return null;
}
// Real timers, for the same reason: the on-demand import resolves through
// module loading that fake timers do not advance.
const settle = () => act(() => new Promise<void>((done) => { setTimeout(done, 400); }));

beforeEach(() => {
  vi.clearAllMocks();
  reads.mockReset();
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    reads(String(input));
    return new Response(JSON.stringify({
      workspaces: [{ id: "A", name: "App", active: true, focus_mode: true }],
      active_id: "A", max_workspaces: null,
    }), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("answers a burst of workspace events with one read", async () => {
  render(<Probe />);
  await settle();
  expect(reads).toHaveBeenCalledTimes(1);
  expect(reads).toHaveBeenLastCalledWith("/api/agentic-ide/workspaces");

  // A switch announces the mode and the workspace back to back, and every pane
  // of a grid whose workspace went away asks for a re-read at once.
  act(() => {
    window.dispatchEvent(new CustomEvent("jarvis:agentic-ide-mode", { detail: {} }));
    for (let pane = 0; pane < 16; pane += 1) {
      window.dispatchEvent(new CustomEvent("jarvis:agentic-ide-changed", { detail: { reason: "stale workspace" } }));
    }
  });
  await settle();
  expect(reads).toHaveBeenCalledTimes(2);
  expect(events.setCodingMode).toHaveBeenLastCalledWith({ active: true, hasWorkspace: true, workspace: "App" });

  // A later event is a new burst and is read again.
  act(() => { window.dispatchEvent(new CustomEvent("jarvis:agentic-ide-changed", { detail: {} })); });
  await settle();
  expect(reads).toHaveBeenCalledTimes(3);
});
