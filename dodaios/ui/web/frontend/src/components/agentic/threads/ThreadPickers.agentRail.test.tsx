import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useAgentRailPreferences } from "@/components/agentchat/agentRailPreferences";
import { useSavedDisabledProviders } from "@/lib/agentProviderPrefs";
import type { ComposerDraft, ProviderOption } from "@/store/agentChat";
import { AgentModelPicker } from "./ThreadPickers";

vi.mock("@/i18n", () => ({ useT: () => (key: string) => key, useLocaleChunk: () => true }));

afterEach(() => {
  cleanup();
  useAgentRailPreferences.setState({ favoritesOnly: false, favorites: [], hidden: [] });
  useAgentRailPreferences.persist.clearStorage();
  useSavedDisabledProviders.setState({ disabled: null });
});

const providers = [
  { id: "opencode", label: "OpenCode", cli_installed: false, connected: false, curated_models: [{ id: "remote", label: "Remote model" }] },
  { id: "codex", label: "Codex", cli_installed: true, connected: true, curated_models: [{ id: "sol", label: "Sol model" }] },
  { id: "claude", label: "Claude Code", cli_installed: true, connected: false, curated_models: [{ id: "opus", label: "Opus model" }] },
] as unknown as ProviderOption[];

const draft = { provider: "codex", model: "sol" } as ComposerDraft;

function openPicker() {
  const onPick = vi.fn();
  render(<AgentModelPicker providers={providers} liveModels={{}} draft={draft} lockedProvider={null} onPick={onPick} />);
  fireEvent.click(screen.getByTestId("thread-model-picker"));
  return onPick;
}

const rail = (id: string) => screen.getByTestId(`composer-model-rail-${id}`);
const search = () => screen.getByTestId("thread-model-picker-search");

describe("IDE agent picker rail", () => {
  it("shows installed agents first, with missing installations grey and unavailable models disabled", () => {
    const onPick = openPicker();
    const ids = Array.from(screen.getByRole("toolbar").querySelectorAll("button")).map((button) => button.dataset.testid);
    expect(ids.slice(1, 4)).toEqual(["composer-model-rail-codex", "composer-model-rail-claude", "composer-model-rail-opencode"]);
    expect(rail("claude").classList.contains("opacity-50")).toBe(false);
    expect(rail("opencode").classList.contains("opacity-50")).toBe(true);
    expect(rail("opencode").getAttribute("aria-label")).toContain("agent_chat.provider_not_installed");
    fireEvent.click(rail("opencode"));
    const remoteOption = screen.getByRole("option", { name: /Remote model/ });
    expect(remoteOption.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(remoteOption);
    expect(onPick).not.toHaveBeenCalled();
  });

  it("filters by favorite agents, persists the filter across opens and restores hidden agents", () => {
    openPicker();
    fireEvent.contextMenu(rail("codex"));
    // The agent's own menu, not the star on a model's row.
    fireEvent.click(within(screen.getByRole("group", { name: "Codex" })).getByRole("button", { name: "agent_chat.favorite_add" }));
    fireEvent.click(rail("favorites"));
    expect(rail("favorites").getAttribute("aria-pressed")).toBe("true");
    const saved = localStorage.getItem("jarvis.ide.agentRail");
    expect(saved && JSON.parse(saved).state).toMatchObject({ favoritesOnly: true, favorites: ["codex"] });
    expect(screen.queryByTestId("composer-model-rail-claude")).toBeNull();
    fireEvent.change(search(), { target: { value: "Opus" } });
    expect(screen.queryByRole("option", { name: /Opus model/ })).toBeNull();
    fireEvent.keyDown(search(), { key: "Escape" });
    fireEvent.click(screen.getByTestId("thread-model-picker"));
    expect(rail("favorites").getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(rail("favorites"));
    fireEvent.keyDown(rail("codex"), { key: "F10", shiftKey: true });
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "agent_chat.favorite_remove" }));
    fireEvent.click(screen.getByRole("button", { name: "ide_threads.hide_agent" }));
    expect(screen.queryByTestId("composer-model-rail-codex")).toBeNull();
    expect(screen.getByTestId("thread-model-picker").textContent).toContain("Sol model");
    fireEvent.click(rail("hidden"));
    fireEvent.contextMenu(rail("codex"));
    fireEvent.click(screen.getByRole("button", { name: "ide_threads.restore_agent" }));
    expect(screen.queryByTestId("composer-model-rail-hidden")).toBeNull();
    expect(rail("codex")).toBeDefined();
    expect(rail("claude")).toBeDefined();
  });

  it("hides coding agents turned off on the API Keys page", () => {
    const withDisabled = [
      ...providers.slice(0, 2),
      { ...providers[2], enabled: false },
    ] as unknown as ProviderOption[];
    render(<AgentModelPicker providers={withDisabled} liveModels={{}} draft={draft} lockedProvider={null} onPick={vi.fn()} />);
    fireEvent.click(screen.getByTestId("thread-model-picker"));
    expect(screen.queryByTestId("composer-model-rail-claude")).toBeNull();
    expect(rail("codex")).toBeDefined();
    expect(rail("opencode")).toBeDefined();

    // Turning off a provider live via the API Keys store hides it immediately.
    act(() => { useSavedDisabledProviders.setState({ disabled: ["opencode"] }); });
    fireEvent.change(search(), { target: { value: "Remote" } });
    expect(screen.queryByRole("option", { name: /Remote model/ })).toBeNull();
  });
});
