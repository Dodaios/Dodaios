import { cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { usePanelNow } from "@/components/home/PanelStatus";
import { useEventStore } from "@/store/events";
import { useFirstSeatStore } from "@/store/firstSeat";
import { ConnectAiNotice, useFirstSeat } from "./ConnectAiNotice";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  useFirstSeatStore.setState({ state: null, label: "" });
  useEventStore.setState({ connected: false });
});

it("says before the first message that nothing is connected, and leads to connecting it", () => {
  useEventStore.setState({ connected: true });
  useFirstSeatStore.setState({ state: "missing" });
  render(<ConnectAiNotice />);
  expect(screen.getByTestId("connect-ai-notice").textContent).toContain("Connect an AI to start chatting");
  fireEvent.click(screen.getByTestId("connect-ai-action"));
  expect(useEventStore.getState().activeSection).toBe("apikeys");
  // The panel beside the chat does not call that "Ready".
  const panel = renderHook(() => usePanelNow(null, false)).result.current;
  expect(panel).toMatchObject({ state: "no_ai", text: "No AI connected" });
});

it("names a provider whose sign-in cannot be checked", () => {
  useFirstSeatStore.setState({ state: "unverified", label: "OpenCode" });
  render(<ConnectAiNotice />);
  expect(screen.getByTestId("connect-ai-notice").textContent).toContain("can't check whether OpenCode is signed in");
});

it("stays away while a provider can answer", () => {
  useFirstSeatStore.setState({ state: "ready", label: "Codex" });
  const { container } = render(<ConnectAiNotice />);
  expect(container.innerHTML).toBe("");
});

it("asks again when a key was saved or the person comes back, and stops once the chat is in use", async () => {
  const refresh = vi.fn(async () => undefined);
  useFirstSeatStore.setState({ state: "missing", refresh });
  useEventStore.setState({ connected: true });
  const hook = renderHook(({ active }) => useFirstSeat(active), { initialProps: { active: true } });
  expect(refresh).toHaveBeenCalledTimes(1);
  window.dispatchEvent(new CustomEvent("jarvis:secret-configured"));
  window.dispatchEvent(new Event("focus"));
  expect(refresh).toHaveBeenCalledTimes(3);
  hook.rerender({ active: false });
  await waitFor(() => expect(useFirstSeatStore.getState().state).toBeNull());
  window.dispatchEvent(new Event("focus"));
  expect(refresh).toHaveBeenCalledTimes(3);
});
