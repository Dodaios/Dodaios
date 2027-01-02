import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AccountUsage, AgentAccountsResponse } from "@/lib/agentAccountsApi";
import type { ComposerDraft, ProviderOption } from "@/store/agentChat";

const api = vi.hoisted(() => ({ fetchAgentAccounts: vi.fn(), fetchAgentUsage: vi.fn() }));
vi.mock("@/lib/agentAccountsApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/agentAccountsApi")>()),
  ...api,
}));

import { AgentModelPicker } from "./ThreadPickers";

function seat(id: string, platform: string) {
  return {
    id,
    platform,
    label: id,
    config_dir: `/seats/${platform}`,
    builtin: true,
    connected: true,
    mode: "subscription",
    message: "",
    email: null,
    tier: null,
  };
}

const accounts: AgentAccountsResponse = {
  platforms: [
    { platform: "claude", display_name: "Claude Code", active_account: "claude:default", accounts: [seat("claude:default", "claude")] },
    { platform: "devin", display_name: "Devin", active_account: "devin:default", accounts: [seat("devin:default", "devin")] },
    { platform: "antigravity", display_name: "Google Gemini", active_account: "antigravity:default", accounts: [seat("antigravity:default", "antigravity")] },
  ],
};

const readings: AccountUsage[] = [
  {
    account_id: "claude:default",
    platform: "claude",
    status: "ok",
    source: "live",
    as_of: 0,
    message: "",
    plan: "Pro",
    windows: [
      { kind: "session", percent: 96, severity: "critical", resets_at: null, window_minutes: 300, scope_label: null, raw_label: null },
      { kind: "weekly", percent: 42, severity: "normal", resets_at: null, window_minutes: 10080, scope_label: null, raw_label: null },
    ],
  },
  {
    account_id: "devin:default",
    platform: "devin",
    status: "ok",
    source: "live",
    as_of: 0,
    message: "",
    plan: "Free",
    windows: [
      { kind: "session", percent: 3, severity: "normal", resets_at: null, window_minutes: 1440, scope_label: null, raw_label: null },
      { kind: "weekly", percent: 1, severity: "normal", resets_at: null, window_minutes: 10080, scope_label: null, raw_label: null },
    ],
  },
  {
    account_id: "antigravity:default",
    platform: "antigravity",
    status: "ok",
    source: "live",
    as_of: 0,
    message: "",
    plan: null,
    windows: [
      { kind: "session", percent: 84, severity: "warning", resets_at: null, window_minutes: 300, scope_label: null, raw_label: null },
    ],
  },
];

const providers = [
  { id: "claude-api", label: "Anthropic Claude", family: "anthropic", agent: "claude", runner: "claude-cli", cli_installed: true, connected: true, curated_models: [{ id: "opus", label: "Opus" }] },
  { id: "devin", label: "Devin", family: "devin", agent: "devin", runner: "devin-cli", cli_installed: true, connected: true, curated_models: [{ id: "swe", label: "SWE" }] },
  { id: "antigravity", label: "Antigravity", family: "google", agent: "antigravity", runner: "agy-cli", cli_installed: true, connected: true, curated_models: [{ id: "gemini-4-neon", label: "Gemini 4 Neon" }] },
  { id: "openai", label: "OpenAI", family: "openai", agent: null, runner: "api", cli_installed: null, connected: true, curated_models: [{ id: "gpt-5", label: "GPT-5" }] },
] as unknown as ProviderOption[];

beforeEach(() => {
  api.fetchAgentAccounts.mockResolvedValue(accounts);
  api.fetchAgentUsage.mockResolvedValue({ accounts: readings, ttl_seconds: 60, generated_at: 0 });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("AgentModelPicker quota badges", () => {
  it("draws rail gauges with severity for every CLI with readable usage and a header bar for the active agent", async () => {
    const draft = { provider: "devin", model: "swe" } as ComposerDraft;
    render(<AgentModelPicker providers={providers} liveModels={{}} draft={draft} lockedProvider={null} onPick={vi.fn()} />);
    expect(api.fetchAgentUsage).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId("thread-model-picker"));

    const claudeGauge = await screen.findByTestId("composer-model-rail-usage-claude-api");
    expect(claudeGauge.dataset.severity).toBe("critical");
    expect(screen.getByTestId("composer-model-rail-claude-api").getAttribute("aria-label")).toContain("96%");

    const agyGauge = screen.getByTestId("composer-model-rail-usage-antigravity");
    expect(agyGauge.dataset.severity).toBe("warning");
    expect(screen.getByTestId("composer-model-rail-antigravity").getAttribute("aria-label")).toContain("84%");

    const devinGauge = screen.getByTestId("composer-model-rail-usage-devin");
    expect(devinGauge.dataset.severity).toBe("normal");
    expect(screen.queryByTestId("composer-model-rail-usage-openai")).toBeNull();

    const header = screen.getByTestId("composer-model-quota");
    expect(header.dataset.severity).toBe("normal");
    expect(header.textContent).toContain("Free");
    expect(header.textContent).toContain("3%");
    expect(header.textContent).toContain("1%");

    fireEvent.click(screen.getByTestId("composer-model-rail-claude-api"));
    expect(screen.getByTestId("composer-model-quota").dataset.severity).toBe("critical");
    expect(screen.getByTestId("composer-model-quota").textContent).toContain("96%");
  });

  it("does not read local subscription quotas for remote-computer threads", async () => {
    const draft = { provider: "devin", model: "swe", computerId: "mac-studio" } as ComposerDraft;
    render(<AgentModelPicker providers={providers} liveModels={{}} draft={draft} lockedProvider={null} onPick={vi.fn()} />);
    fireEvent.click(screen.getByTestId("thread-model-picker"));
    await Promise.resolve();
    expect(api.fetchAgentUsage).not.toHaveBeenCalled();
    expect(screen.queryByTestId("composer-model-quota")).toBeNull();
  });
});
