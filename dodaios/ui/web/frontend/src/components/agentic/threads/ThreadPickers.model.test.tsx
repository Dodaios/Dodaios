import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ComposerDraft, ProviderOption } from "@/store/agentChat";

import { AgentModelPicker } from "./ThreadPickers";

vi.mock("@/i18n", () => ({ useT: () => (key: string) => key }));

afterEach(cleanup);

const providers = [
  { id: "openai-codex", agent: "codex", label: "OpenAI Codex", connected: true, curated_models: [{ id: "gpt-6.2-astra", label: "GPT-6.2 Astra" }] },
  { id: "google-antigravity", agent: "antigravity", label: "Antigravity", connected: true, curated_models: [{ id: "gemini-neon", label: "Gemini Neon" }] },
  { id: "claude-api", agent: "claude", label: "Anthropic Claude", connected: true, curated_models: [{ id: "claude-opus-5-5", label: "Claude Opus 5.5" }] },
] as unknown as ProviderOption[];

function shown(provider: string, model: string, locked: string | null): string {
  const draft = { provider, model } as unknown as ComposerDraft;
  render(<AgentModelPicker providers={providers} liveModels={{}} draft={draft} lockedProvider={locked} onPick={() => undefined} />);
  return screen.getByTestId("thread-model-picker").textContent ?? "";
}

describe("AgentModelPicker names what runs", () => {
  it("shows the model a started thread reported", () => {
    const text = shown("openai-codex", "gpt-6.2-astra", "openai-codex");
    expect(text).toContain("GPT-6.2 Astra");
    expect(text).not.toContain("Codex");
  });

  it("names only the model beside the agent's mark, without the family word", () => {
    const text = shown("claude-api", "claude-opus-5-5", "claude-api");
    expect(text).toContain("Opus 5.5");
    expect(text).not.toContain("Claude");
    // Hovering still names the agent in words.
    expect(document.querySelector('[title="Claude Code · Claude Opus 5.5"]')).not.toBeNull();
  });

  it("names the model for both a resolved model and a historical rejected pair, the runner only when it has no mark", () => {
    expect(shown("google-antigravity", "gemini-neon", "google-antigravity")).toContain("Gemini Neon");
    cleanup();
    expect(shown("openai-codex", "Gemini Neon", "openai-codex")).toContain("Gemini Neon");
    cleanup();
    expect(shown("removed-runner", "custom", "removed-runner")).toContain("removed-runner · custom");
  });

  it("shows the agent, never a call to choose one, until a started thread names its model", () => {
    const text = shown("openai-codex", "", "openai-codex");
    expect(text).toContain("Codex");
    expect(text).not.toContain("choose_agent");
  });

  it("still asks for an agent before a thread has one", () => {
    expect(shown("", "", null)).toContain("choose_agent");
  });

  it("names a reported long-context model by its list name, and any other by its id", () => {
    expect(shown("claude-api", "claude-opus-5-5[1m]", "claude-api")).toContain("Opus 5.5");
    cleanup();
    expect(shown("openai-codex", "my-own-model", "openai-codex")).toContain("my-own-model");
  });

  it("renders model cost tag, usage badge and usage tip when opened", () => {
    const pricedProviders = [
      {
        id: "claude-api",
        agent: "claude",
        label: "Anthropic Claude",
        family: "claude",
        runner: "api",
        keyless: false,
        connected: true,
        curated_models: [
          {
            id: "claude-opus-5-5",
            label: "Claude Opus 5.5",
            pricing: { billing: "api", input_per_mtok: 4, output_per_mtok: 20, cost_tier: "high" },
            use_case: "thinking",
          },
        ],
      },
    ] as unknown as ProviderOption[];
    const draft = { provider: "claude-api", model: "claude-opus-5-5" } as unknown as ComposerDraft;
    render(<AgentModelPicker providers={pricedProviders} liveModels={{}} draft={draft} lockedProvider={null} onPick={() => undefined} />);
    fireEvent.click(screen.getByTestId("thread-model-picker"));
    expect(screen.getByTestId("model-cost-tag")).toBeTruthy();
    expect(screen.getByText("agent_chat.model_use_thinking")).toBeTruthy();
    expect(screen.getByText(/agent_chat\.model_use_thinking_tip/)).toBeTruthy();
  });
});
