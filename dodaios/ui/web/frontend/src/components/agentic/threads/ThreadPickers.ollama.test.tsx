import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ComposerDraft, ProviderOption } from "@/store/agentChat";
import { AgentModelPicker } from "./ThreadPickers";
import { threadAgents } from "./threadModel";

vi.mock("@/i18n", () => ({ useT: () => (key: string) => key, useLocaleChunk: () => true }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const providers = ["Dodaios", "Local CLI", "Missing"].map((harness, index) => ({
  id: index ? "ollama-" + index : "ollama", model_source_id: "ollama", label: "Ollama", family: "ollama",
  connected: index !== 2, keyless: true, harness, cli_installed: index ? index === 1 : null, curated_models: [],
})) as unknown as ProviderOption[];

function open(ok = true) {
  const onPick = vi.fn();
  const draft = { provider: "ollama-1", model: "code:latest" } as ComposerDraft;
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok, json: async () => [
    { id: "code:latest", label: "Local model", tools: true, cloud: false },
    { id: "code:cloud", label: "Cloud model", tools: true, cloud: true },
    { id: "old:cloud", label: "Unavailable", tools: false, cloud: true },
  ] }));
  render(<AgentModelPicker providers={threadAgents(providers)} liveModels={{}} draft={draft}
    lockedProvider={null} onPick={onPick} />);
  fireEvent.click(screen.getByTestId("thread-model-picker"));
  return onPick;
}

it("keeps a single rail entry and preserves the harness across explicit cloud selection", async () => {
  const onPick = open();
  expect(await screen.findByRole("option", { name: /Local model/ })).toBeTruthy();
  expect(screen.getAllByTestId("composer-model-rail-ollama")).toHaveLength(1);
  expect(screen.getByRole("option", { name: /Unavailable/ }).getAttribute("aria-disabled")).toBe("true");
  fireEvent.click(screen.getByRole("option", { name: /Cloud model/ }));
  expect(onPick).toHaveBeenCalledWith("ollama-1", "code:cloud");
});

it("keeps the model when changing harnesses and disables missing binaries", async () => {
  const onPick = open();
  fireEvent.keyDown(await screen.findByTestId("thread-model-picker-search"), { key: "Escape" });
  fireEvent.click(screen.getByTestId("thread-harness-picker"));
  expect(screen.getByRole("option", { name: /Missing/ }).getAttribute("aria-disabled")).toBe("true");
  fireEvent.click(screen.getByRole("option", { name: /Dodaios/ }));
  expect(onPick).toHaveBeenCalledWith("ollama", "code:latest");
});

it("never substitutes a default model when the inventory fails", async () => {
  const onPick = open(false);
  fireEvent.click(await screen.findByText("ide_threads.model_offline"));
  expect(onPick).not.toHaveBeenCalled();
});
