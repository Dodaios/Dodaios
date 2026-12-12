import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import QuickChatWindow from "./QuickChatWindow";

const embedded = vi.hoisted(() => vi.fn(() => false));
vi.mock("@/lib/embeddedDesktop", () => ({ hasEmbeddedDesktopBridge: embedded }));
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
  vi.stubGlobal("matchMedia", () => ({ matches: false }));
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ ok: true })));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("folds into the bar and keeps the original composer and unsent text", async () => {
  const { container } = render(<QuickChatWindow />);
  const field = screen.getByRole("textbox");
  fireEvent.change(field, { target: { value: "draft" } });
  fireEvent.click(screen.getByTestId("collapse-chat"));
  expect(screen.getByRole("main").dataset.phase).toBe("closing");
  await act(() => vi.advanceTimersByTimeAsync(220));
  expect(screen.getByRole("main").dataset.phase).toBe("closed");
  fireEvent.click(container.querySelector(".quick-chat-pill")!);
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
  expect(fetch).toHaveBeenCalledWith("/api/window/command", expect.objectContaining({
    body: JSON.stringify({ action: "minimize", view: "quick-chat" }),
  }));
  fireEvent(window, new Event("dodaios:bar-expand"));
  expect(screen.getByRole("main").dataset.phase).toBe("opening");
});
