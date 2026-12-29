import { afterEach, expect, it, vi } from "vitest";
import type { FirstSeat } from "@/lib/firstSeat";
import { useAgentChatStore } from "@/store/agentChat";
import { useFirstSeatStore } from "@/store/firstSeat";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  useFirstSeatStore.setState({ state: null, label: "" });
});

function backend(...states: FirstSeat[]): string[] {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push(method);
    const body = method === "POST" ? { changed: true } : (states.length > 1 ? states.shift() : states[0]);
    return { ok: true, status: 200, json: async () => body };
  }));
  return calls;
}

it("moves a chat nothing answered yet to the provider connected since", async () => {
  const newChat = vi.spyOn(useAgentChatStore.getState(), "newChat").mockImplementation(() => undefined);
  const calls = backend({ state: "movable", label: "" }, { state: "ready", label: "OpenAI" });
  await useFirstSeatStore.getState().refresh();
  expect(calls).toEqual(["GET", "POST", "GET"]);
  expect(newChat).toHaveBeenCalledOnce();
  expect(useFirstSeatStore.getState()).toMatchObject({ state: "ready", label: "OpenAI" });
});

it("claims nothing when the backend cannot say", async () => {
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  useFirstSeatStore.setState({ state: "missing" });
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 503 })));
  await useFirstSeatStore.getState().refresh();
  expect(useFirstSeatStore.getState().state).toBeNull();
});
