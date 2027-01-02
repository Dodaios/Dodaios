import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AccountUsage, AgentAccountsResponse } from "@/lib/agentAccountsApi";

const api = vi.hoisted(() => ({ fetchAgentAccounts: vi.fn(), fetchAgentUsage: vi.fn() }));
vi.mock("@/lib/agentAccountsApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/agentAccountsApi")>()), ...api,
}));
vi.mock("@/store/tiling", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/store/tiling")>()),
  isSectionOnScreen: () => true,
}));

import { ThreadPlanUsage } from "./ThreadPlanUsage";

function account(id: string, email: string) {
  return { id, platform: "claude", label: id, config_dir: `/seats/${id}`, builtin: id === "default",
    connected: true, mode: "subscription", message: "", email, tier: null };
}

const accounts: AgentAccountsResponse = {
  platforms: [{ platform: "claude", display_name: "Claude Code", active_account: "second",
    accounts: [account("default", "one@example.com"), account("second", "two@example.com")] }],
};

function reading(id: string, session: number, weekly: number, fable = 0): AccountUsage {
  return { account_id: id, platform: "claude", status: "ok", source: "live", as_of: 0, message: "", plan: "Ultra",
    windows: [
      { kind: "session", percent: session, severity: session >= 95 ? "critical" : "normal", resets_at: null, window_minutes: 300, scope_label: null, raw_label: null },
      { kind: "weekly", percent: weekly, severity: "normal", resets_at: null, window_minutes: 10080, scope_label: null, raw_label: null },
      { kind: "weekly_scoped", percent: fable, severity: fable >= 80 ? "warning" : "normal", resets_at: null, window_minutes: 10080, scope_label: "Fable", raw_label: null },
    ] };
}

beforeEach(() => {
  api.fetchAgentAccounts.mockResolvedValue(accounts);
  api.fetchAgentUsage.mockResolvedValue({ accounts: [reading("default", 10, 20), reading("second", 97, 59, 86)], ttl_seconds: 60, generated_at: 0 });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("ThreadPlanUsage", () => {
  it("shows the active seat's weekly limit, and every limit on click", async () => {
    render(<ThreadPlanUsage platform="claude" className="" />);
    const chip = await screen.findByTestId("thread-plan-usage");
    expect(chip.textContent).toContain("Ultra");
    expect(chip.textContent).toContain("Week 59%");
    expect(chip.textContent).not.toContain("Fable");
    expect(chip.dataset.severity).toBe("normal");
    fireEvent.click(chip);
    const details = await screen.findByTestId("thread-plan-usage-details");
    expect(details.querySelectorAll("[data-testid=subscription-window]")).toHaveLength(3);
    expect(screen.getByText("two@example.com")).toBeTruthy();
  });

  it("draws nothing for a thread without a CLI plan", async () => {
    const { container } = render(<ThreadPlanUsage platform="" className="" />);
    await Promise.resolve();
    expect(container.innerHTML).toBe("");
    expect(api.fetchAgentUsage).not.toHaveBeenCalled();
  });

  it("draws nothing when the plan cannot be read", async () => {
    api.fetchAgentUsage.mockResolvedValue({ accounts: [{ ...reading("second", 0, 0), status: "unavailable", windows: [] }], ttl_seconds: 60, generated_at: 0 });
    render(<ThreadPlanUsage platform="claude" className="" />);
    await vi.waitFor(() => expect(api.fetchAgentUsage).toHaveBeenCalled());
    expect(screen.queryByTestId("thread-plan-usage")).toBeNull();
  });

  it("promotes an exhausted daily quota over a non-exhausted weekly quota and shows limit-reached state", async () => {
    api.fetchAgentAccounts.mockResolvedValue({
      platforms: [{
        platform: "devin",
        display_name: "Devin",
        active_account: "devin:default",
        accounts: [{ ...account("devin:default", "dev@example.com"), platform: "devin" }],
      }],
    });
    api.fetchAgentUsage.mockResolvedValue({
      accounts: [{
        account_id: "devin:default",
        platform: "devin",
        status: "ok",
        source: "live",
        as_of: 0,
        message: "",
        plan: "Pro",
        windows: [
          { kind: "session", percent: 100, severity: "critical", resets_at: null, window_minutes: 1440, scope_label: null, raw_label: null },
          { kind: "weekly", percent: 25, severity: "normal", resets_at: null, window_minutes: 10080, scope_label: null, raw_label: null },
          { kind: "other", percent: 50, severity: "normal", resets_at: null, window_minutes: null, scope_label: null, raw_label: "25 / 50 ACU" },
        ],
      }],
      ttl_seconds: 60,
      generated_at: 0,
    });
    render(<ThreadPlanUsage platform="devin" className="" />);
    const chip = await screen.findByTestId("thread-plan-usage");
    expect(chip.textContent).toContain("Pro");
    expect(chip.textContent).toContain("1 d 100%");
    expect(chip.dataset.severity).toBe("critical");
    expect(chip.dataset.exhausted).toBe("true");
    fireEvent.click(chip);
    const details = await screen.findByTestId("thread-plan-usage-details");
    const rows = details.querySelectorAll("[data-testid=subscription-window]");
    expect(rows).toHaveLength(3);
    expect((rows[0] as HTMLElement).dataset.exhausted).toBe("true");
    expect(rows[0].textContent).toContain("Limit reached (100%)");
    expect(rows[2].textContent).toContain("25 / 50 ACU");
  });
});
