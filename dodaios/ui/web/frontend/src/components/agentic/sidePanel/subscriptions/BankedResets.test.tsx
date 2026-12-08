import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { AccountResets } from "@/lib/agentResetsApi";

let consumeAccountReset: typeof import("@/lib/agentResetsApi").consumeAccountReset;
let fetchAccountResets: typeof import("@/lib/agentResetsApi").fetchAccountResets;
let ResetRequestError: typeof import("@/lib/agentResetsApi").ResetRequestError;
let openExternalUrl: typeof import("@/lib/openExternal").openExternalUrl;
let BankedResets: typeof import("./BankedResets").BankedResets;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/lib/agentResetsApi", async () => ({
    ...await vi.importActual<typeof import("@/lib/agentResetsApi")>("@/lib/agentResetsApi"),
    consumeAccountReset: vi.fn(), fetchAccountResets: vi.fn(),
  }));
  vi.doMock("@/lib/openExternal", () => ({ openExternalUrl: vi.fn(async () => true) }));
  ({ consumeAccountReset, fetchAccountResets, ResetRequestError } = await import("@/lib/agentResetsApi"));
  ({ openExternalUrl } = await import("@/lib/openExternal"));
  ({ BankedResets } = await import("./BankedResets"));
});

afterAll(() => {
  vi.doUnmock("@/lib/agentResetsApi");
  vi.doUnmock("@/lib/openExternal");
  vi.resetModules();
});

const inventory: AccountResets = {
  account_id: "codex:test", status: "ok", available_count: 3,
  credits: [{ id: "credit-1", title: "Full reset", description: "A saved reset", expires_at: "2099-11-01T12:00:00Z", redeemable: true }],
  can_redeem: true, account_key: "a".repeat(64), manage_url: "https://chatgpt.com/codex/settings/usage", as_of: 1, usage: null,
};
const onUsage = vi.fn();
const mount = () => render(<BankedResets accountId="codex:test" accountName="seat@example.test" revision={0} onUsage={onUsage} />);
beforeEach(() => {
  vi.clearAllMocks();
  sessionStorage.clear();
  vi.mocked(fetchAccountResets).mockResolvedValue(inventory);
  vi.mocked(consumeAccountReset).mockResolvedValue({ outcome: "reset", resets: { ...inventory, available_count: 0, credits: [], can_redeem: false } });
});
afterEach(cleanup);

it("shows the authoritative count, expiry and selected account before sending", async () => {
  mount();
  await screen.findByText("3 available");
  expect(screen.getByText(/Expires/).textContent).toContain("2099");
  fireEvent.click(screen.getByRole("button", { name: "Use reset" }));
  expect(screen.getByRole("group").textContent).toContain("seat@example.test");
  expect(consumeAccountReset).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(consumeAccountReset).not.toHaveBeenCalled();
});

it("consumes once after confirmation and updates inventory", async () => {
  mount();
  await screen.findByText("3 available");
  fireEvent.click(screen.getByRole("button", { name: "Use reset" }));
  const confirm = screen.getByRole("button", { name: "Confirm and use reset" });
  fireEvent.click(confirm);
  fireEvent.click(confirm);
  await screen.findByText("0 available");
  expect(consumeAccountReset).toHaveBeenCalledTimes(1);
  expect(consumeAccountReset).toHaveBeenCalledWith("codex:test", expect.objectContaining({ credit_id: "credit-1", account_key: inventory.account_key }));
  expect(sessionStorage.getItem("subscription-reset:codex:test")).toBeNull();
});

it("retains the same attempt across lost replies and panel remounts without auto-retry", async () => {
  vi.mocked(consumeAccountReset).mockRejectedValueOnce(new Error("offline"));
  const view = mount();
  await screen.findByText("3 available");
  fireEvent.click(screen.getByRole("button", { name: "Use reset" }));
  fireEvent.click(screen.getByRole("button", { name: "Confirm and use reset" }));
  await screen.findByRole("alert");
  const attempt = vi.mocked(consumeAccountReset).mock.calls[0][1];
  view.unmount();
  mount();
  await screen.findByText("3 available");
  expect(consumeAccountReset).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Check / retry same request" }));
  await screen.findByText("0 available");
  expect(vi.mocked(consumeAccountReset).mock.calls[1][1]).toEqual(attempt);
});

it("clears a rejected account identity without silently using the replacement account", async () => {
  vi.mocked(consumeAccountReset).mockRejectedValueOnce(new ResetRequestError("account_changed"));
  mount();
  await screen.findByText("3 available");
  fireEvent.click(screen.getByRole("button", { name: "Use reset" }));
  fireEvent.click(screen.getByRole("button", { name: "Confirm and use reset" }));
  await screen.findByRole("alert");
  expect(sessionStorage.getItem("subscription-reset:codex:test")).toBeNull();
  expect(screen.queryByRole("button", { name: "Use reset" })).toBeNull();
});

it("explains count-only inventory and lets the service select the next reset", async () => {
  vi.mocked(fetchAccountResets).mockResolvedValue({ ...inventory, credits: null });
  mount();
  await screen.findByText(/reports a count only/);
  fireEvent.click(screen.getByRole("button", { name: "Use reset" }));
  fireEvent.click(screen.getByRole("button", { name: "Confirm and use reset" }));
  await waitFor(() => expect(consumeAccountReset).toHaveBeenCalledWith("codex:test", expect.objectContaining({ credit_id: null })));
});

it("does not offer expired reset details", async () => {
  vi.mocked(fetchAccountResets).mockResolvedValue({ ...inventory, credits: [{ ...inventory.credits![0], expires_at: "2000-01-01T00:00:00Z" }] });
  mount();
  await screen.findByText("3 available");
  expect((screen.getByRole("button", { name: "Use reset" }) as HTMLButtonElement).disabled).toBe(true);
});

it("offers a browser handoff without pretending to know the provider's reset count", async () => {
  vi.mocked(fetchAccountResets).mockResolvedValue({ ...inventory, status: "browser", available_count: null, credits: null, can_redeem: false, manage_url: "https://claude.ai/settings/usage" });
  mount();
  await screen.findByText(/manages resets on its usage page/);
  expect(screen.queryByText("0 available")).toBeNull();
  expect(screen.queryByRole("button", { name: "Use reset" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Open provider usage" }));
  expect(openExternalUrl).toHaveBeenCalledWith("https://claude.ai/settings/usage");
  expect(screen.getByText(/In the browser/).textContent).toContain("seat@example.test");
});

it("keeps the account identity that was presented for confirmation across refreshes", async () => {
  mount();
  await screen.findByText("3 available");
  fireEvent.click(screen.getByRole("button", { name: "Use reset" }));
  vi.mocked(fetchAccountResets).mockResolvedValue({ ...inventory, account_key: "b".repeat(64), available_count: 4 });
  fireEvent.click(screen.getByRole("button", { name: "Refresh resets" }));
  await screen.findByText("4 available");
  fireEvent.click(screen.getByRole("button", { name: "Confirm and use reset" }));
  await waitFor(() => expect(consumeAccountReset).toHaveBeenCalledWith("codex:test", expect.objectContaining({ account_key: inventory.account_key })));
});

it("lists a Claude seat's kept resets with what is left, and offers none for use here", async () => {
  vi.mocked(fetchAccountResets).mockResolvedValue({
    ...inventory, account_id: "claude:test", available_count: 3, can_redeem: false, account_key: null,
    manage_url: "https://claude.ai/settings/usage",
    credits: [
      { id: "grant-1", title: "Welcome reset", description: null, expires_at: "2099-11-01T12:00:00Z", redeemable: false,
        resets_left: 2, resets_total: 3, usable_now: false, use_requires_limit: true },
      { id: "weekly", title: null, description: null, expires_at: null, redeemable: false, kind: "weekly",
        resets_left: 1, resets_total: 1, usable_now: true, next_available_at: null },
    ],
  });
  mount();
  await screen.findByText("3 available");
  expect(screen.getByText("Welcome reset")).toBeTruthy();
  expect(screen.getByText(/2 of 3 left/).textContent).toContain("usable once you reach a limit");
  expect(screen.getByText("Weekly reset")).toBeTruthy();
  expect(screen.getByText(/1 of 1 left/).textContent).toContain("usable now");
  expect(screen.queryByRole("button", { name: "Use reset" })).toBeNull();
  expect(screen.getByText(/Claude Code offers these resets/)).toBeTruthy();
});
