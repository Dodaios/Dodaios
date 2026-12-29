import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AccountPlatformGroup, AgentAccount, LoginFlowState } from "@/lib/agentAccountsApi";
import { SUBSCRIPTION_CHANGED } from "@/lib/subscriptionEvents";
import { useSubscriptionLogins } from "@/lib/subscriptionLogin";
import { useEventStore } from "@/store/events";
import { AddSubscription } from "./AddSubscription";
import { useSeatLogin } from "./seatLogin";

function seat(id: string, platform: string, extra: Partial<AgentAccount> = {}): AgentAccount {
  return {
    id, platform, label: id, config_dir: `/home/u/${id}`, builtin: false, connected: true,
    mode: "subscription", message: "", email: `${id}@example.com`, tier: null, ...extra,
  };
}

const flowState = (accountId: string, extra: Partial<LoginFlowState> = {}): LoginFlowState => ({
  flow_id: "f1", account_id: accountId, platform: "claude", label: "Claude Code 3", status: "awaiting_input",
  url: "https://login.example.com/authorize", code_expected: true, message: "", tail: "", finished: false, ...extra,
});

/** A stand-in for the account routes: seats, and one sign-in whose state a test moves on. */
let groups: AccountPlatformGroup[];
let flow: LoginFlowState | null;
let startRefusal: string;
let calls: string[];
let changes: number;
const onChange = () => { changes += 1; };

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const claude = () => groups[0].accounts;

async function backend(url: string, init?: RequestInit): Promise<Response> {
  const method = init?.method ?? "GET";
  if (method !== "GET") calls.push(`${method} ${decodeURIComponent(url)}`);
  if (url === "/api/agent-accounts" && method === "POST") {
    const { platform, label } = JSON.parse(String(init?.body)) as { platform: string; label: string };
    const account = seat("new", platform, { label, connected: false, email: null });
    groups.find((group) => group.platform === platform)!.accounts.push(account);
    return json({ account, platforms: groups });
  }
  if (url === "/api/agent-accounts") return json({ platforms: groups });
  if (url.endsWith("/login-flow")) {
    if (startRefusal) return json({ detail: startRefusal }, 409);
    flow = flowState(decodeURIComponent(url.split("/")[3]));
    return json({ flow });
  }
  if (url.includes("/login-flow/")) {
    if (method === "DELETE" && flow && !flow.finished) flow = { ...flow, status: "cancelled", finished: true };
    return flow ? json({ flow }) : json({ detail: "That sign-in is no longer running." }, 404);
  }
  if (url.endsWith("/login")) return json({ message: "Finish it in the window that opened." });
  if (method === "DELETE") {
    const id = decodeURIComponent(url.split("/")[3].split("?")[0]);
    for (const group of groups) group.accounts = group.accounts.filter((account) => account.id !== id);
    return json({ platforms: groups });
  }
  return json({ connected: false });
}

const settle = (ms = 0) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const toasts = () => useEventStore.getState().toasts.map((item) => item.message);

async function start(platform = "claude") {
  render(<AddSubscription platforms={groups} />);
  fireEvent.click(screen.getByTestId("subscription-add"));
  fireEvent.click(screen.getByTestId(`subscription-add-${platform}`));
  await settle();
}

/** The person approved in the browser: the seat holds a login now. */
async function approve(email: string) {
  Object.assign(claude().find((account) => account.id === flow!.account_id)!, { connected: true, email });
  flow = { ...flow!, status: "success", finished: true };
  await settle(1200);
}

beforeEach(() => {
  vi.useFakeTimers();
  groups = [
    { platform: "claude", display_name: "Claude Code", active_account: "c1",
      accounts: [seat("c1", "claude", { builtin: true }), seat("c2", "claude", { label: "Claude Code 2" })] },
    { platform: "grok-build", display_name: "Grok Build", active_account: "g1",
      accounts: [seat("g1", "grok-build", { builtin: true, connected: false, email: null })] },
  ];
  flow = null;
  startRefusal = "";
  calls = [];
  changes = 0;
  useSeatLogin.setState({ login: null });
  useSubscriptionLogins.setState({ steps: {} });
  useEventStore.setState({ toasts: [] });
  vi.stubGlobal("fetch", vi.fn(backend));
  window.addEventListener(SUBSCRIPTION_CHANGED, onChange);
});

afterEach(() => {
  cleanup();
  useSeatLogin.setState({ login: null });
  window.removeEventListener(SUBSCRIPTION_CHANGED, onChange);
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("AddSubscription", () => {
  it("offers every tool the backend lists, and the Google login only while it is missing", () => {
    const { rerender } = render(<AddSubscription platforms={groups} />);
    fireEvent.click(screen.getByTestId("subscription-add"));
    expect(screen.getByTestId("subscription-add-claude")).toBeTruthy();
    expect(screen.getByTestId("subscription-add-grok-build")).toBeTruthy();
    expect(screen.getByTestId("subscription-add-antigravity")).toBeTruthy();
    rerender(<AddSubscription platforms={[...groups, { platform: "antigravity", display_name: "Antigravity",
      active_account: "a", accounts: [seat("a", "antigravity")] }]} />);
    expect(screen.queryByTestId("subscription-add-antigravity")).toBeNull();
  });

  it("mints a seat, shows the sign-in link and reports the new account", async () => {
    await start();
    expect(calls).toEqual(["POST /api/agent-accounts", "POST /api/agent-accounts/new/login-flow"]);
    expect(claude()[2].label).toBe("Claude Code 3");
    expect(screen.getByTestId("login-flow-url").textContent).toContain("login.example.com");
    expect(screen.getByText("Waiting for the sign-in to finish in the browser…")).toBeTruthy();
    await approve("second@example.com");
    expect(useSeatLogin.getState().login).toBeNull();
    expect(changes).toBe(1);
    expect(toasts()).toEqual(["second@example.com is connected."]);
    expect(screen.getByTestId("subscription-add")).toBeTruthy();
  });

  it("signs in the tool's own login first instead of minting a second seat", async () => {
    await start("grok-build");
    expect(calls).toEqual(["POST /api/agent-accounts/g1/login-flow"]);
    fireEvent.click(screen.getByLabelText("Cancel sign-in"));
    await settle();
    expect(calls).toEqual(["POST /api/agent-accounts/g1/login-flow", "DELETE /api/agent-accounts/login-flow/f1"]);
  });

  it("keeps the sign-in while the tab is away", async () => {
    await start();
    cleanup();
    await settle(3000);
    render(<AddSubscription platforms={groups} />);
    expect(screen.getByTestId("login-flow-new")).toBeTruthy();
  });

  it("removes the seat it minted when the person cancels", async () => {
    await start();
    fireEvent.click(screen.getByLabelText("Cancel sign-in"));
    await settle();
    expect(calls.slice(2)).toEqual(["DELETE /api/agent-accounts/login-flow/f1", "DELETE /api/agent-accounts/new"]);
    expect(claude()).toHaveLength(2);
  });

  it("keeps a login that landed just before the cancel", async () => {
    await start();
    flow = { ...flow!, status: "success", finished: true };
    fireEvent.click(screen.getByLabelText("Cancel sign-in"));
    await settle();
    expect(claude()).toHaveLength(3);
    expect(changes).toBe(1);
  });

  it("says why a sign-in could not start, and tries again on the same seat", async () => {
    startRefusal = "Claude CLI is not installed.";
    await start();
    expect(screen.getByText("Claude CLI is not installed.")).toBeTruthy();
    startRefusal = "";
    fireEvent.click(screen.getByText("Try again"));
    await settle();
    expect(screen.getByTestId("login-flow-url")).toBeTruthy();
    expect(calls.filter((call) => call === "POST /api/agent-accounts")).toHaveLength(1);
  });

  it("hands over to a terminal window when the in-app sign-in cannot run", async () => {
    startRefusal = "This host cannot run the sign-in in-app.";
    await start();
    fireEvent.click(screen.getByText("Use a terminal window instead"));
    await settle();
    expect(calls.at(-1)).toBe("POST /api/agent-accounts/new/login");
    expect(toasts()).toEqual(["Finish it in the window that opened."]);
    expect(claude()).toHaveLength(3);
  });

  it("points out an account that was already connected and offers another one", async () => {
    await start();
    await approve("C1@example.com");
    expect(screen.getByTestId("subscription-add-duplicate").textContent).toContain("C1@example.com");
    expect(toasts()).toEqual([]);
    fireEvent.click(screen.getByText("Use a different account"));
    await settle();
    expect(calls.slice(2)).toEqual([
      "DELETE /api/agent-accounts/new?remove_files=true",
      "POST /api/agent-accounts",
      "POST /api/agent-accounts/new/login-flow",
    ]);
    expect(screen.getByTestId("login-flow-url")).toBeTruthy();
  });

  it("keeps a second plan on the same address when the person says so", async () => {
    await start();
    await approve("c1@example.com");
    fireEvent.click(screen.getByText("Keep it anyway"));
    expect(useSeatLogin.getState().login).toBeNull();
    expect(claude()).toHaveLength(3);
  });
});
