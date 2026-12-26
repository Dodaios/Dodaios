import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { ComposerSpeed } from "./ComposerSpeed";

const state = vi.hoisted(() => ({
  providerById: () => ({ speed_picker: true }),
  draft: { provider: "runner", model: "m", accountId: "first", speed: "" },
  surface: "jarvis",
  setDraft: vi.fn(),
}));

vi.mock("./AgentChatStoreContext", () => ({
  useAgentChat: (select: (s: typeof state) => unknown) => select(state),
}));
vi.mock("@/i18n", () => ({ useT: () => (key: string) => key }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("requires consent, clears the speed list on login change and lets a stale pick be reset", async () => {
  const confirm = vi.fn();
  vi.stubGlobal("confirm", confirm);
  const fetch = vi.fn().mockResolvedValueOnce({
    ok: true, json: async () => [{ id: "fast.scope", label: "Fast", cost: "extra" }],
  }).mockRejectedValue(new Error("offline"));
  vi.stubGlobal("fetch", fetch);
  const view = render(<ComposerSpeed />);
  const button = await screen.findByTestId("composer-speed");
  fireEvent.click(button);
  fireEvent.click(screen.getByText("Fast"));
  expect(screen.getByRole("dialog").textContent).toContain("agent_chat.speed_extra");
  const cancel = screen.getByRole("button", { name: "common.cancel" });
  expect(document.activeElement).toBe(cancel);
  fireEvent.click(cancel);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(state.setDraft).not.toHaveBeenCalled();
  fireEvent.click(button);
  fireEvent.click(screen.getByText("Fast"));
  fireEvent.click(screen.getByRole("button", { name: "agent_chat.speed_accept_paid" }));
  expect(state.setDraft).toHaveBeenCalledWith({ speed: "fast.scope" });
  fireEvent.click(button);
  fireEvent.click(screen.getByText("Fast"));
  expect(screen.getByRole("dialog")).toBeTruthy();
  state.draft = { ...state.draft, accountId: "second" };
  view.rerender(<ComposerSpeed />);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.queryByTestId("composer-speed")).toBeNull();
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  state.draft = { ...state.draft, speed: "fast.scope" };
  view.rerender(<ComposerSpeed />);
  fireEvent.click(screen.getByTestId("composer-speed"));
  fireEvent.click(screen.getByText("agent_chat.speed_off"));
  expect(state.setDraft).toHaveBeenLastCalledWith({ speed: "" });
  expect(confirm).not.toHaveBeenCalled();
});
