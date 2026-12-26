import { afterEach, expect, it, vi } from "vitest";
import { listenForQuickChat, showMainWindow } from "./quickChat";
import { useEventStore } from "@/store/events";

const openConversation = vi.hoisted(() => vi.fn());
const openThread = vi.hoisted(() => vi.fn());
vi.mock("@/components/layout/AssistantRow", () => ({ openAssistantConversation: openConversation }));
vi.mock("@/components/agentic/threads/openCodingThread", () => ({ openCodingThread: openThread }));
vi.mock("@/lib/embeddedDesktop", () => ({ hasEmbeddedDesktopBridge: () => true }));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  openConversation.mockClear();
  openThread.mockClear();
});

it("focuses the shell, opens the sidebar's one conversation and waits for acknowledgment", async () => {
  const request = vi.fn(async () => Response.json({ ok: true }));
  vi.stubGlobal("fetch", request);
  const close = listenForQuickChat();
  try {
    expect(await showMainWindow("chats")).toBe(true);
    expect(request).toHaveBeenCalledWith("/api/window/focus", expect.objectContaining({ method: "POST" }));
    expect(openConversation).toHaveBeenCalledOnce();
  } finally {
    close?.();
  }
});

it("lets links in the compact composer reach settings in the main window", async () => {
  vi.stubGlobal("fetch", async () => Response.json({ ok: true }));
  const previous = useEventStore.getState().activeSection;
  const close = listenForQuickChat();
  try {
    expect(await showMainWindow("apikeys")).toBe(true);
    expect(useEventStore.getState().activeSection).toBe("apikeys");
    expect(openConversation).not.toHaveBeenCalled();
  } finally {
    close?.();
    useEventStore.setState({ activeSection: previous });
  }
});

it("opens a coding agent thread in the main window when clicked from the bar chat", async () => {
  vi.stubGlobal("fetch", async () => Response.json({ ok: true }));
  const close = listenForQuickChat();
  try {
    expect(await showMainWindow("agentic-ide", { codingThreadId: "session-42" })).toBe(true);
    expect(openThread).toHaveBeenCalledWith("session-42");
    expect(openConversation).not.toHaveBeenCalled();
  } finally {
    close?.();
  }
});

it("keeps the compact window accessible when focusing the shell fails", async () => {
  vi.stubGlobal("fetch", async () => Response.json({ ok: false }));
  expect(await showMainWindow("chats")).toBe(false);
});

it("does not minimize on a missing acknowledgment", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("fetch", async () => Response.json({ ok: true }));
  const opened = showMainWindow("chats");
  await vi.advanceTimersByTimeAsync(8100);
  expect(await opened).toBe(false);
  expect(vi.getTimerCount()).toBe(0);
});
