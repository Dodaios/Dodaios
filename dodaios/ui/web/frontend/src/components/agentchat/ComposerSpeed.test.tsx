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
  const confirm = vi.fn().mockReturnValueOnce(false).mockReturnValueOnce(true);
  vi.stubGlobal("confirm", confirm);
  const fetch = vi.fn().mockResolvedValueOnce({
    ok: true, json: async () => [{ id: "fast.scope", label: "Fast", cost: "extra" }],
  }).mockRejectedValue(new Error("offline"));
  vi.stubGlobal("fetch", fetch);
  const view = render(<ComposerSpeed />);
  const button = await screen.findByTestId("composer-speed");
  fireEvent.click(button);
  fireEvent.click(screen.getByText("Fast"));
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining("agent_chat.speed_extra"));
  expect(state.setDraft).not.toHaveBeenCalled();
  fireEvent.click(button);
  fireEvent.click(screen.getByText("Fast"));
  expect(state.setDraft).toHaveBeenCalledWith({ speed: "fast.scope" });
  state.draft = { ...state.draft, accountId: "second" };
  view.rerender(<ComposerSpeed />);
  expect(screen.queryByTestId("composer-speed")).toBeNull();
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  state.draft = { ...state.draft, speed: "fast.scope" };
  view.rerender(<ComposerSpeed />);
  fireEvent.click(screen.getByTestId("composer-speed"));
  fireEvent.click(screen.getByText("agent_chat.speed_off"));
  expect(state.setDraft).toHaveBeenLastCalledWith({ speed: "" });
  expect(confirm).toHaveBeenCalledTimes(2);
});
