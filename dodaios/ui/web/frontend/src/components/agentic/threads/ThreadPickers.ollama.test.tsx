import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ComposerDraft, ProviderOption } from "@/store/agentChat";
import { AgentModelPicker } from "./ThreadPickers";
import { defaultHarness, threadAgents } from "./threadModel";

vi.mock("@/i18n", () => ({ useT: () => (key: string) => key, useLocaleChunk: () => true }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const providers = ["", "claude", "codex", "opencode"].map((agent, index) => ({
  id: agent ? "ollama-" + agent : "ollama", model_source_id: "ollama", label: "Ollama", family: "ollama",
  harness_agent: agent, default_harness: agent === "claude",
  connected: index !== 3, keyless: true, harness: ["Dodaios", "Anthropic Claude", "OpenAI Codex", "OpenCode"][index],
  cli_installed: index ? index !== 3 : null, curated_models: [],
})) as unknown as ProviderOption[];

function open(ok = true, provider = "ollama-codex") {
  const onPick = vi.fn();
  const draft = { provider, model: "code:latest" } as ComposerDraft;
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
  expect(onPick).toHaveBeenCalledWith("ollama-codex", "code:cloud");
});

it("keeps the model when changing harnesses and disables missing binaries", async () => {
  const onPick = open();
  fireEvent.keyDown(await screen.findByTestId("thread-model-picker-search"), { key: "Escape" });
  fireEvent.click(screen.getByTestId("thread-harness-picker"));
  expect(screen.getByRole("option", { name: /OpenCode/ }).getAttribute("aria-disabled")).toBe("true");
  expect(screen.queryByRole("option", { name: /Dodaios/ })).toBeNull();
  expect(screen.getAllByRole("option")).toHaveLength(3);
  for (const agent of ["claude", "codex", "opencode"]) {
    expect(screen.getAllByTestId("agent-mark-" + agent)[0].getAttribute("data-logo")).toBeTruthy();
  }
  expect(screen.getByTestId("thread-harness-picker").querySelector('[data-testid="agent-mark-codex"]')).toBeTruthy();
  fireEvent.click(screen.getByRole("option", { name: /Claude Code/ }));
  expect(onPick).toHaveBeenCalledWith("ollama-claude", "code:latest");
});

it("never substitutes a default model when the inventory fails", async () => {
  const onPick = open(false);
  fireEvent.click(await screen.findByText("ide_threads.model_offline"));
  expect(onPick).not.toHaveBeenCalled();
});

it("prefers the designated default regardless of order and skips missing installations", () => {
  expect(defaultHarness([...providers].reverse(), "ollama")?.id).toBe("ollama-claude");
  expect(defaultHarness(providers.filter((row) => !row.default_harness), "ollama")?.id).toBe("ollama-codex");
});

it("selects the default harness when entering Ollama from another provider", async () => {
  const onPick = open(true, "other");
  fireEvent.click(screen.getByTestId("composer-model-rail-ollama"));
  fireEvent.click(await screen.findByRole("option", { name: /Local model/ }));
  expect(onPick).toHaveBeenCalledWith("ollama-claude", "code:latest");
});
