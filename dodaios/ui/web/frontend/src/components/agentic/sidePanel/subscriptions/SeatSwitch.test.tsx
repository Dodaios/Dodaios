import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import {
  fetchAgentAccounts,
  fetchAccountConnectors,
  fetchAgentUsage,
  fetchAutoSwitch,
  fetchModelFallback,
  fetchProviderFailover,
  switchSeat,
  updateAccountConnectors,
  updateAutoSwitch,
  updateModelFallback,
  updateProviderFailover,
  type AgentAccount,
  type AutoSwitchState,
  type ProviderFailoverState,
} from "@/lib/agentAccountsApi";
import { useEventStore } from "@/store/events";
import { SubscriptionsTab } from "./SubscriptionsTab";

vi.mock("@/lib/agentAccountsApi", async () => {
  const actual = await vi.importActual<typeof import("@/lib/agentAccountsApi")>("@/lib/agentAccountsApi");
  return {
    ...actual,
    fetchAgentAccounts: vi.fn(),
    fetchAgentUsage: vi.fn(),
    fetchAutoSwitch: vi.fn(),
    fetchModelFallback: vi.fn(),
    fetchAccountConnectors: vi.fn(),
    updateAccountConnectors: vi.fn(),
    fetchProviderFailover: vi.fn(),
    switchSeat: vi.fn(),
    updateAutoSwitch: vi.fn(),
    updateModelFallback: vi.fn(),
    updateProviderFailover: vi.fn(),
  };
});

function account(id: string, extra: Partial<AgentAccount> = {}): AgentAccount {
  return {
    id,
    platform: "claude",
    label: `Seat ${id}`,
    config_dir: `/home/u/${id}`,
    builtin: false,
    connected: true,
    mode: "subscription",
    message: "",
    email: `${id}@example.com`,
    tier: null,
    ...extra,
  };
}

const ACCOUNTS = {
  platforms: [
    {
      platform: "claude",
      display_name: "Claude Code",
      active_account: "c1",
      accounts: [account("c1"), account("c2"), account("c3")],
    },
  ],
};

const STATE: AutoSwitchState = {
  enabled: true,
  at_percent: 97,
  watching: true,
  exhausted: [{ account_id: "c3", until: Date.now() / 1000 + 3600 }],
  events: [
    {
      at: Date.now() / 1000 - 60,
      platform: "claude",
      reason: "limit",
      to_account: "c1",
      to_label: "Seat c1",
      from_label: "Seat c3",
      moved: 2,
      queued: 0,
    },
  ],
};

const FAILOVER_STATE: ProviderFailoverState = {
  enabled: false,
  order: ["codex", "claude"],
  thresholds: { codex: 90, claude: 95 },
  weekly_thresholds: {},
  return_policy: "stay",
  wait_if_reset_under_s: 180,
  platforms: [
    {
      platform: "codex",
      runner: "codex-cli",
      display_name: "Codex",
      connected_subscription: true,
      spent_percent: 42,
      weekly_percent: 20,
      threshold: 90,
      weekly_threshold: null,
      exhausted_until: null,
      available: true,
    },
    {
      platform: "claude",
      runner: "claude-cli",
      display_name: "Claude Code",
      connected_subscription: true,
      spent_percent: 15,
      weekly_percent: 10,
      threshold: 95,
      weekly_threshold: null,
      exhausted_until: null,
      available: true,
    },
  ],
  preview: [
    {
      from_platform: "codex",
      from_label: "Codex",
      next_platform: "claude",
      next_label: "Claude Code",
      next_model: "claude-fable-5-2",
      next_spent_percent: 15,
    },
  ],
  events: [],
};

beforeEach(() => {
  useEventStore.setState({ activeSection: "agentic-ide" });
  vi.mocked(fetchAgentAccounts).mockResolvedValue(ACCOUNTS);
  vi.mocked(fetchAgentUsage).mockResolvedValue({ accounts: [], ttl_seconds: 60, generated_at: 0 });
  vi.mocked(fetchAutoSwitch).mockResolvedValue(STATE);
  vi.mocked(fetchModelFallback).mockResolvedValue({ enabled: true, chains: { "claude-cli": ["claude-fable-5-2", "claude-opus-5-5"] } });
  vi.mocked(fetchAccountConnectors).mockResolvedValue({ enabled: true });
  vi.mocked(fetchProviderFailover).mockResolvedValue(FAILOVER_STATE);
});

afterEach(() => {
  cleanup();
  vi.mocked(fetchAgentAccounts).mockReset();
  vi.mocked(fetchAgentUsage).mockReset();
  vi.mocked(fetchAutoSwitch).mockReset();
  vi.mocked(switchSeat).mockReset();
  vi.mocked(updateAutoSwitch).mockReset();
  vi.mocked(fetchProviderFailover).mockReset();
  vi.mocked(updateProviderFailover).mockReset();
});

async function rows() {
  render(<SubscriptionsTab />);
  await screen.findByTestId("auto-switch-bar");
  return screen.findAllByTestId("subscription-row");
}

describe("seat switching in the Subscriptions tab", () => {
  it("offers a one-click switch on every row except the active one", async () => {
    const [active, second, third] = await rows();
    expect(within(active).queryByTestId("seat-switch")).toBeNull();
    expect(within(second).getByTestId("seat-switch")).toBeTruthy();
    expect(within(third).getByTestId("seat-switch")).toBeTruthy();
  });

  it("moves the tool and its running agents with one click and says what happened", async () => {
    vi.mocked(switchSeat).mockResolvedValue({
      active_account: "c2",
      active_label: "Seat c2",
      moved: 2,
      queued: 1,
      message: "",
    });
    const [, second] = await rows();
    fireEvent.click(within(second).getByTestId("seat-switch"));
    await waitFor(() => expect(switchSeat).toHaveBeenCalledWith("claude", "c2"));
    const notice = await screen.findByTestId("seat-switch-notice");
    expect(notice.textContent).toContain("Seat c2");
    expect(notice.textContent).toContain("2");
    expect(notice.textContent).toContain("1");
    // The account list is read again so the Active badge follows.
    await waitFor(() => expect(vi.mocked(fetchAgentAccounts).mock.calls.length).toBeGreaterThan(1));
  });

  it("reports a failed switch instead of pretending", async () => {
    vi.mocked(switchSeat).mockRejectedValue(new Error("That account no longer exists."));
    const [, second] = await rows();
    fireEvent.click(within(second).getByTestId("seat-switch"));
    const notice = await screen.findByTestId("seat-switch-notice");
    expect(notice.textContent).toContain("That account no longer exists.");
  });

  it("marks a seat that is used up and shows the last automatic switch", async () => {
    const [, , third] = await rows();
    expect(within(third).getByTestId("seat-empty")).toBeTruthy();
    const event = await screen.findByTestId("seat-switch-event");
    expect(event.textContent).toContain("Seat c3");
    expect(event.textContent).toContain("Seat c1");
  });

  it("turns automatic switching off", async () => {
    vi.mocked(updateAutoSwitch).mockResolvedValue({ ...STATE, enabled: false });
    await rows();
    fireEvent.click(screen.getByTestId("auto-switch-toggle"));
    await waitFor(() => expect(updateAutoSwitch).toHaveBeenCalledWith({ enabled: false }));
  });

  it("turns the model switch at a limit off", async () => {
    vi.mocked(updateModelFallback).mockResolvedValue({ enabled: false, chains: {} });
    await rows();
    const toggle = await screen.findByTestId("model-fallback-toggle");
    expect(toggle.getAttribute("aria-checked")).toBe("true");
    fireEvent.click(toggle);
    await waitFor(() => expect(updateModelFallback).toHaveBeenCalledWith(false));
    await waitFor(() => expect(screen.getByTestId("model-fallback-toggle").getAttribute("aria-checked")).toBe("false"));
  });

  it("starts coding threads without the account connectors when switched off", async () => {
    vi.mocked(updateAccountConnectors).mockResolvedValue({ enabled: false });
    await rows();
    const toggle = await screen.findByTestId("account-connectors-toggle");
    expect(toggle.getAttribute("aria-checked")).toBe("true");
    fireEvent.click(toggle);
    await waitFor(() => expect(updateAccountConnectors).toHaveBeenCalledWith(false));
    await waitFor(() => expect(screen.getByTestId("account-connectors-toggle").getAttribute("aria-checked")).toBe("false"));
  });

  it("enables cross-provider failover and renders per-provider thresholds and preview", async () => {
    vi.mocked(updateProviderFailover).mockResolvedValue({ ...FAILOVER_STATE, enabled: true });
    await rows();
    const toggle = await screen.findByTestId("provider-failover-toggle");
    expect(toggle.getAttribute("aria-checked")).toBe("false");
    fireEvent.click(toggle);
    await waitFor(() => expect(updateProviderFailover).toHaveBeenCalledWith({ enabled: true }));
    await screen.findByTestId("provider-failover-details");
    expect(screen.getByTestId("provider-threshold-row-codex")).toBeTruthy();
    expect(screen.getByTestId("provider-threshold-row-claude")).toBeTruthy();
    expect(screen.getByTestId("provider-failover-preview").textContent).toContain("Codex → Claude Code");
  });

  it("draws no switching UI on a backend without the feature", async () => {
    vi.mocked(fetchAutoSwitch).mockResolvedValue(null);
    render(<SubscriptionsTab />);
    await screen.findAllByTestId("subscription-row");
    expect(screen.queryByTestId("auto-switch-bar")).toBeNull();
    expect(screen.queryByTestId("seat-switch")).toBeNull();
  });
});
