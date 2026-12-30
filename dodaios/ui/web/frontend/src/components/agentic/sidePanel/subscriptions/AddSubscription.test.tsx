import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { loadLocaleChunk } from "@/i18n";
import type { AccountPlatformGroup, AgentAccount, LoginFlowState, SingleLogin } from "@/lib/agentAccountsApi";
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

const single = (platform: string, display_name: string, sign_in: SingleLogin["sign_in"], connected = false): SingleLogin => ({
  platform, display_name, sign_in, key_slot: sign_in === "key" ? "zai_api_key" : "", key_url: "",
  account: seat(`${platform}:default`, platform, { label: display_name, builtin: true, connected, email: null }),
});

vi.mock("@/components/agentic/AgentInstallDialog", () => ({
  AgentInstallDialog: ({ agent, onClose }: { agent: string; onClose: (installed: boolean) => void }) => (
    <button data-testid={`installer-${agent}`} onClick={() => onClose(true)} />
  ),
}));

/** A stand-in for the account routes: seats, and one sign-in whose state a test moves on. */
let groups: AccountPlatformGroup[];
let singles: SingleLogin[];
let missing: string[];
let flow: LoginFlowState | null;
let startRefusal: string;
let calls: string[];
let changes: number;
const onChange = () => { changes += 1; };

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const claude = () => groups[0].accounts;

async function backend(url: string, init?: RequestInit): Promise<Response> {
  const method = init?.method ?? "GET";
  if (url.endsWith("/recheck")) {
    const name = url.split("/")[4];
    return json({ name, display_name: name, installed: !missing.includes(name), version: null });
  }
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
  render(<AddSubscription accounts={{ platforms: groups, single_logins: singles }} />);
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

beforeAll(() => loadLocaleChunk("providers", "en"));

beforeEach(() => {
  vi.useFakeTimers();
  groups = [
    { platform: "claude", display_name: "Claude Code", active_account: "c1",
      accounts: [seat("c1", "claude", { builtin: true }), seat("c2", "claude", { label: "Claude Code 2" })] },
    { platform: "grok-build", display_name: "Grok Build", active_account: "g1",
      accounts: [seat("g1", "grok-build", { builtin: true, connected: false, email: null })] },
  ];
  singles = [
    single("antigravity", "Antigravity", "terminal", true), single("devin", "Devin", "terminal"),
    single("kimi", "Kimi Code", "guided"), single("glm", "GLM Coding Plan", "key"),
  ];
  missing = [];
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
  const picker = () => screen.getAllByTestId(/^subscription-add-(?!picker)/).map((row) => row.dataset.testid!.slice(17));

  it("offers every subscription, and says which single login is already there", () => {
    render(<AddSubscription accounts={{ platforms: groups, single_logins: singles }} />);
    fireEvent.click(screen.getByTestId("subscription-add"));
    expect(picker()).toEqual(["claude", "grok-build", "antigravity", "devin", "kimi", "glm"]);
    const antigravity = screen.getByTestId("subscription-add-antigravity") as HTMLButtonElement;
    expect(antigravity.disabled).toBe(true);
    expect(antigravity.textContent).toContain("Connected");
    expect(screen.getByTestId("subscription-add-devin").textContent).not.toContain("Connected");
  });

  it("offers what an older backend can sign in to", () => {
    render(<AddSubscription accounts={{ platforms: [...groups, { platform: "antigravity", display_name: "Antigravity",
      active_account: "a", accounts: [seat("a", "antigravity")] }] }} />);
    fireEvent.click(screen.getByTestId("subscription-add"));
    expect(picker()).toEqual(["claude", "grok-build"]);
  });

  it("signs in to a single login in the app", async () => {
    await start("kimi");
    expect(calls).toEqual(["POST /api/agent-accounts/kimi:default/login-flow"]);
    expect(screen.getByTestId("login-flow-url")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Cancel sign-in"));
    await settle();
    expect(calls.at(-1)).toBe("DELETE /api/agent-accounts/login-flow/f1");
  });

  it("opens the tool's own sign-in where that is the only way", async () => {
    await start("devin");
    expect(calls).toEqual(["POST /api/devin/login"]);
    expect(useSubscriptionLogins.getState().steps.devin).toBe("waiting");
  });

  it("takes the key of a plan that signs in with one", async () => {
    await start("glm");
    fireEvent.change(screen.getByTestId("provider-key-input"), { target: { value: "made-up" } });
    fireEvent.click(screen.getByTestId("provider-key-save"));
    await settle();
    expect(calls).toEqual(["POST /api/secrets/zai_api_key"]);
    expect(changes).toBe(1);
    expect(screen.queryByTestId("subscription-add-key")).toBeNull();
  });

  it("installs a missing tool first, then signs in", async () => {
    missing = ["kimi"];
    await start("kimi");
    expect(calls).toEqual([]);
    fireEvent.click(await vi.waitFor(() => screen.getByTestId("installer-kimi")));
    await settle();
    expect(calls).toEqual(["POST /api/agent-accounts/kimi:default/login-flow"]);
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
    render(<AddSubscription accounts={{ platforms: groups, single_logins: singles }} />);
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
