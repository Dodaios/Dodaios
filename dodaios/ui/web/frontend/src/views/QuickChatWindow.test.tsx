import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import QuickChatWindow from "./QuickChatWindow";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";

const embedded = vi.hoisted(() => vi.fn(() => false));
const showMain = vi.hoisted(() => vi.fn(async () => true));
vi.mock("@/lib/embeddedDesktop", () => ({ hasEmbeddedDesktopBridge: embedded }));
vi.mock("@/lib/quickChat", () => ({ showMainWindow: showMain }));
vi.mock("@/hooks/useWebSocket", () => ({ useWebSocket: () => undefined }));
vi.mock("@/hooks/useVoiceStatus", () => ({ useVoiceStatus: () => undefined }));
vi.mock("@/hooks/useAssistantNameSeed", () => ({ useAssistantNameSeed: () => undefined }));
vi.mock("@/components/nodes/peek/NodePeekHost", () => ({ NodePeekHost: () => null }));
vi.mock("@/components/EditContextMenu", () => ({ EditContextMenu: () => null }));
vi.mock("@/components/ToastLayer", () => ({ ToastLayer: () => null }));
vi.mock("@/components/home/AssistantChat", () => ({
  AssistantChat: () => <textarea className="dodaios-composer-textarea" />,
}));

beforeEach(() => {
  vi.useFakeTimers();
  embedded.mockReturnValue(false);
  showMain.mockClear();
  showMain.mockResolvedValue(true);
  useEventStore.setState({ activeSection: "chats" });
  useIdeThreadsStore.setState({ selection: { projectId: "", sessionId: null }, layout: "threads" });
  vi.stubGlobal("matchMedia", () => ({ matches: false }));
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ ok: true })));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it.each([
  ["Windows NT 10.0; Win64; x64", true, true],
  ["Windows NT 10.0; Win64; x64", false, false],
  ["Macintosh; Intel Mac OS X", true, false],
  ["X11; Linux x86_64", true, false],
] as const)("uses the system outline for %s with Electron=%s only when opaque", async (platform, desktop, native) => {
  const ua = vi.spyOn(navigator, "userAgent", "get").mockReturnValue(`Mozilla/5.0 (${platform})`);
  try {
    embedded.mockReturnValue(desktop);
    if (desktop) vi.stubGlobal("dodaiosDesktop", { shell: "electron", windowCommand: async () => ({ ok: true }) });
    render(<QuickChatWindow />);
    const chat = screen.getByTestId("quick-chat");
    const check = () => expect(chat.hasAttribute("data-native-frame")).toBe(native);
    check();
    await act(() => vi.advanceTimersByTimeAsync(370));
    check();
    fireEvent.click(screen.getByTestId("collapse-chat"));
    check();
  } finally {
    ua.mockRestore();
  }
});

it("folds into the bar and keeps the original composer and unsent text", async () => {
  const { container } = render(<QuickChatWindow />);
  const field = screen.getByRole("textbox");
  fireEvent.change(field, { target: { value: "draft" } });
  fireEvent.click(screen.getByTestId("collapse-chat"));
  expect(screen.getByRole("main").dataset.phase).toBe("closing");
  await act(() => vi.advanceTimersByTimeAsync(220));
  expect(screen.getByTestId("quick-chat").dataset.phase).toBe("closed");
  fireEvent.click(container.querySelector(".quick-chat-reopen")!);
  await act(() => vi.advanceTimersByTimeAsync(32));
  expect(document.activeElement).toBe(field);
  expect(screen.getByRole("textbox")).toBe(field);
  expect(screen.getByDisplayValue("draft")).toBe(field);
});

it("lets Escape dismiss a menu first and only minimizes its own window", async () => {
  embedded.mockReturnValue(true);
  render(<QuickChatWindow />);
  const menu = render(<div role="menu" />);
  document.addEventListener("keydown", () => menu.unmount(), { once: true });
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("menu")).toBeNull();
  expect(screen.getByRole("main").dataset.phase).toBe("opening");
  fireEvent.keyDown(window, { key: "Escape" });
  await act(() => vi.advanceTimersByTimeAsync(220));
  expect(screen.getByTestId("quick-chat").querySelector("button.quick-chat-reopen")).toBeNull();
  expect(fetch).toHaveBeenCalledWith("/api/window/command", expect.objectContaining({
    body: JSON.stringify({ action: "minimize", view: "quick-chat" }),
  }));
  fireEvent(window, new Event("dodaios:bar-expand"));
  expect(screen.getByRole("main").dataset.phase).toBe("opening");
});

it("leaves no substitute bar on desktop and keeps the draft across repeated native handoffs", async () => {
  embedded.mockReturnValue(true);
  const windowCommand = vi.fn(async () => ({ ok: true }));
  vi.stubGlobal("dodaiosDesktop", { shell: "electron", windowCommand });
  render(<QuickChatWindow />);
  const chat = screen.getByTestId("quick-chat");
  const field = screen.getByRole("textbox");
  fireEvent.change(field, { target: { value: "draft" } });

  for (let count = 1; count <= 3; count++) {
    fireEvent.click(screen.getByTestId("collapse-chat"));
    expect(chat.querySelector(".quick-chat-pill, .quick-chat-reopen")).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(220));
    expect(windowCommand).toHaveBeenCalledTimes(count);
    expect(windowCommand).toHaveBeenCalledWith("minimize", "quick-chat");
    expect(chat.dataset.phase).toBe("closed");
    expect(chat.querySelector(".quick-chat-pill, .quick-chat-reopen")).toBeNull();
    fireEvent(document, new Event("visibilitychange"));
    expect(chat.dataset.phase).toBe("closed");
    fireEvent(window, new Event("dodaios:bar-expand"));
    await act(() => vi.advanceTimersByTimeAsync(32));
    expect(chat.dataset.phase).toBe("opening");
    expect(screen.getByDisplayValue("draft")).toBe(field);
  }
  expect(fetch).not.toHaveBeenCalledWith("/api/window/command", expect.anything());
});

it("does not close a reopened chat when the previous hide completes late", async () => {
  embedded.mockReturnValue(true);
  let finish!: () => void;
  const delayed = new Promise((resolve) => { finish = () => resolve({ ok: true }); });
  vi.stubGlobal("dodaiosDesktop", { shell: "electron", windowCommand: () => delayed });
  render(<QuickChatWindow />);
  fireEvent.click(screen.getByTestId("collapse-chat"));
  await act(() => vi.advanceTimersByTimeAsync(220));
  fireEvent(window, new Event("dodaios:bar-expand"));
  await act(async () => { finish(); });
  expect(screen.getByTestId("quick-chat").dataset.phase).toBe("opening");
});

it("recovers a focused desktop chat after a missed expand message", async () => {
  embedded.mockReturnValue(true);
  vi.stubGlobal("dodaiosDesktop", { shell: "electron", windowCommand: async () => ({ ok: true }) });
  const focus = vi.spyOn(document, "hasFocus").mockReturnValue(true);
  try {
    render(<QuickChatWindow />);
    fireEvent.click(screen.getByTestId("collapse-chat"));
    await act(() => vi.advanceTimersByTimeAsync(220));
    expect(screen.getByTestId("quick-chat").dataset.phase).toBe("closed");
    fireEvent(window, new Event("focus"));
    expect(screen.getByTestId("quick-chat").dataset.phase).toBe("opening");
  } finally {
    focus.mockRestore();
  }
});

it("reveals the chat if a hidden host paused the opening animation at its first frame", async () => {
  embedded.mockReturnValue(true);
  render(<QuickChatWindow />);
  const chat = screen.getByTestId("quick-chat");
  expect(chat.dataset.phase).toBe("opening");
  await act(() => vi.advanceTimersByTimeAsync(370));
  expect(chat.dataset.phase).toBe("open");
  expect(screen.getByRole("textbox")).toBeTruthy();
});

it("forwards clicked coding agent links to the main window and collapses the bar chat", async () => {
  embedded.mockReturnValue(true);
  render(<QuickChatWindow />);
  await act(async () => {
    openCodingThread("agent-session-99");
  });
  expect(showMain).toHaveBeenCalledWith("agentic-ide", { codingThreadId: "agent-session-99" });
  expect(useEventStore.getState().activeSection).toBe("chats");
  expect(screen.getByTestId("quick-chat").dataset.phase).toBe("closing");
});

it("waits to dispatch dodaios:bar-ready while the lead transcript is still opening", async () => {
  const { useAgentChatStore } = await import("@/store/agentChat");
  const prev = useAgentChatStore.getState();
  useAgentChatStore.setState({ opening: true, recent: undefined, timeline: { ...prev.timeline, items: [] } });
  const ready = vi.fn();
  window.addEventListener("dodaios:bar-ready", ready);
  try {
    render(<QuickChatWindow />);
    expect(ready).not.toHaveBeenCalled();

    await act(async () => {
      useAgentChatStore.setState({ opening: false });
    });
    expect(ready).toHaveBeenCalledTimes(1);
  } finally {
    window.removeEventListener("dodaios:bar-ready", ready);
    useAgentChatStore.setState({ opening: false, recent: undefined, timeline: prev.timeline });
  }
});
