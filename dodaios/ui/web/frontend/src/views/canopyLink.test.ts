import { createHash } from "node:crypto";
import { waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import * as threads from "@/components/agentic/threads/openCodingThread";
import { useThreadChatStore } from "@/components/agentic/threads/threadModel";
import type { AgentChatSession } from "@/lib/agentChatApi";
import { followCampus, listenForCanopy, relaySelection } from "./canopyLink";

const original = useThreadChatStore.getState().sessions;
const identifier = "local-only-thread";
const slug = createHash("sha256").update("canopy/thread/" + identifier).digest("hex");
const row = { session_id: identifier, surface: "agent", title: "Unknown to player" } as AgentChatSession;

class LocalChannel {
  static endpoints: LocalChannel[] = [];
  static sent: unknown[] = [];
  onmessage: ((message: { data: unknown }) => void) | null = null;
  constructor(readonly name: string) { LocalChannel.endpoints.push(this); }
  postMessage(data: unknown) {
    LocalChannel.sent.push(data);
    for (const other of LocalChannel.endpoints) {
      if (other !== this && other.name === this.name) other.onmessage?.({ data });
    }
  }
  close() {
    LocalChannel.endpoints = LocalChannel.endpoints.filter((other) => this !== other);
  }
}

afterEach(() => {
  window.dispatchEvent(new Event("pagehide"));
  LocalChannel.endpoints = [];
  LocalChannel.sent = [];
  useThreadChatStore.setState({ sessions: original });
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("resolves only in the owning workspace and revokes an evicted window selection", async () => {
  vi.stubGlobal("BroadcastChannel", LocalChannel);
  vi.stubGlobal("crypto", { subtle: { digest: async (_: string, value: Uint8Array) =>
    new Uint8Array(createHash("sha256").update(value).digest()).buffer } });
  vi.spyOn(window, "focus").mockImplementation(() => undefined);
  const open = vi.spyOn(threads, "openCodingThread").mockImplementation(() => undefined);
  useThreadChatStore.setState({ sessions: [row] });
  const button: { click: (() => void) | null } = { click: null };
  let connected = true;
  const relay = relaySelection(() => connected, (factory) => { button.click = factory?.() ?? null; });
  relay.select(slug);
  listenForCanopy();
  listenForCanopy();
  expect(LocalChannel.endpoints).toHaveLength(2);
  await waitFor(() => expect(button.click).toBeTypeOf("function"));
  expect(open).not.toHaveBeenCalled();
  const stale = button.click!;
  stale();
  await waitFor(() => expect(open).toHaveBeenCalledWith(identifier));
  expect(window.focus).toHaveBeenCalledTimes(1);
  expect(JSON.stringify(LocalChannel.sent)).not.toContain(identifier);
  expect(JSON.stringify(LocalChannel.sent)).not.toContain(row.title);
  useThreadChatStore.setState({ sessions: [] });
  expect(button.click).toBeNull();
  stale();
  useThreadChatStore.setState({ sessions: [row] });
  await waitFor(() => expect(button.click).toBeTypeOf("function"));
  connected = false;
  button.click?.();
  relay.dispose();
  expect(open).toHaveBeenCalledTimes(1);
  window.dispatchEvent(new Event("pagehide"));
  expect(LocalChannel.endpoints).toHaveLength(0);
});

it("keeps the window usable without a cross-window messaging implementation", () => {
  vi.stubGlobal("BroadcastChannel", undefined);
  const offer = vi.fn();
  const relay = relaySelection(() => true, offer);
  listenForCanopy();
  relay.select(slug);
  expect(offer).toHaveBeenCalledWith(null);
  relay.dispose();
});

it("projects live seats without titles or IDs and releases the subscription on exit", async () => {
  vi.stubGlobal("BroadcastChannel", LocalChannel);
  vi.stubGlobal("crypto", { subtle: { digest: async (_: string, value: Uint8Array) =>
    new Uint8Array(createHash("sha256").update(value).digest()).buffer } });
  const publish = vi.fn();
  const stop = followCampus(true, publish);
  const other = { ...row, surface: "jarvis" as const, session_id: "hidden" };
  useThreadChatStore.setState({ sessions: [other, row] });
  listenForCanopy();
  await waitFor(() => expect(publish).toHaveBeenLastCalledWith([{ digest: slug, running: false }]));
  useThreadChatStore.setState({ sessions: [{ ...row, running: true }] });
  await waitFor(() => expect(publish).toHaveBeenLastCalledWith([{ digest: slug, running: true }]));
  expect(JSON.stringify(LocalChannel.sent)).not.toContain(identifier);
  expect(JSON.stringify(LocalChannel.sent)).not.toContain(row.title);
  stop();
  useThreadChatStore.setState({ sessions: [] });
  await Promise.resolve();
  expect(publish).toHaveBeenCalledTimes(2);
});
