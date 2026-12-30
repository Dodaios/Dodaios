import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";
import { _resetProvidersCacheForTests } from "@/hooks/useProviders";
import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import { ConnectStep } from "./ConnectStep";

const account = (over: object) => ({
  id: "codex:default", platform: "codex", label: "Default", config_dir: "/home/me/.codex", builtin: true, connected: true,
  mode: "subscription", message: "", email: "me@example.com", tier: "ChatGPT Plus", plan: "ChatGPT Plus", ...over,
});
const team = account({ id: "codex:team", builtin: false, label: "Team", email: "team@example.com", plan: "ChatGPT Business" });
const work = account({ id: "", builtin: false, external: true, label: "work", config_dir: "/home/me/.codex-work", email: "work@example.com", plan: "ChatGPT Pro" });

let replies: Record<string, unknown>;
let addReply: () => { status: number; body: unknown };

beforeAll(async () => { await loadLocaleChunk("onboarding"); });

beforeEach(() => {
  setUiLanguage("en");
  _resetProvidersCacheForTests();
  replies = {
    "/api/providers": { providers: [] },
    "/api/setup/starter-plans": { plans: [], selected: null, custom_id: "custom" },
    "/api/agentic-ide/agents?quick=true": { agents: [
      { name: "codex", display_name: "Codex", installed: true, login: "ready", kind: "cli" },
      { name: "opencode", display_name: "OpenCode", installed: true, login: "unverified", kind: "cli" },
      { name: "glm", display_name: "GLM Coding Plan", installed: true, login: "needs_login", key_slot: "zai_api_key", kind: "cli" },
    ] },
    "/api/agent-chat/catalog?surface=agent": { providers: [] },
    "/api/providers/ollama/local-models/quickstart": {},
    "/api/codex/status": { installed: true, connected: true, mode: "chatgpt", user_email: "me@example.com" },
    "/api/agentic-ide/agents/versions": { codex: "0.172.0", opencode: "1.4.2", glm: "2.1.90" },
    "/api/agent-accounts": { platforms: [{ platform: "codex", active_account: "codex:default", accounts: [account({}), team] }] },
    "/api/agent-accounts/found": { logins: [work] },
  };
  addReply = () => ({ status: 200, body: { platforms: [{ platform: "codex", active_account: "codex:default", accounts: [account({}), team, { ...work, id: "codex:w" }] }] } });
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST" && url === "/api/agent-accounts/found") {
      const { status, body } = addReply();
      return new Response(JSON.stringify(body), { status });
    }
    return new Response(JSON.stringify(replies[url] ?? {}), { status: 200 });
  }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("names version, plan and every account of a coding CLI", async () => {
  render(<ConnectStep onOutcome={vi.fn()} onPick={vi.fn()} />);
  const row = await screen.findByTestId("setup-sub-openai");
  await waitFor(() => expect(row.textContent).toContain("v0.172.0"));
  expect(row.textContent).toContain("Signed in as me@example.com · ChatGPT Plus");
  expect(within(row).getAllByTestId("setup-account").map((e) => e.textContent)).toEqual(["team@example.com · ChatGPT Business"]);
  // A CLI without a sign-in row of its own says its version too.
  expect(screen.getByTestId("setup-cli-opencode").textContent).toContain("v1.4.2");
  // A plan that runs on another CLI's program does not wear that CLI's version.
  expect(screen.getByTestId("setup-cli-glm").textContent).not.toContain("2.1.90");
});

it("adds a login found on this computer with one click and without signing in", async () => {
  const onPick = vi.fn();
  render(<ConnectStep onOutcome={vi.fn()} onPick={onPick} />);
  const found = await screen.findByTestId("setup-found-login");
  expect(found.textContent).toContain("work@example.com · ChatGPT Pro");
  expect(found.textContent).toContain("Already signed in on this computer");
  fireEvent.click(within(found).getByTestId("setup-found-login-add"));
  await waitFor(() => expect(screen.queryByTestId("setup-found-login")).toBeNull());
  expect(screen.getAllByTestId("setup-account").map((e) => e.textContent)).toContain("work@example.com · ChatGPT Pro");
  expect(onPick).toHaveBeenCalledWith({ provider: "codex" });
  const post = vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === "POST")!;
  expect(JSON.parse(String(post[1]!.body))).toEqual({ platform: "codex", config_dir: "/home/me/.codex-work" });
  expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).endsWith("/login"))).toBe(false);
});

it("says why a login could not be added and keeps the offer", async () => {
  addReply = () => ({ status: 422, body: { detail: "That login is not there any more." } });
  render(<ConnectStep onOutcome={vi.fn()} onPick={vi.fn()} />);
  fireEvent.click(await screen.findByTestId("setup-found-login-add"));
  expect((await screen.findByRole("alert")).textContent).toContain("not there any more");
  expect(screen.getByTestId("setup-found-login")).toBeTruthy();
});

it("shows the rows without these facts when the backend cannot tell them", async () => {
  vi.spyOn(console, "info").mockImplementation(() => undefined);
  const answer = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (url, init) =>
    /versions|agent-accounts/.test(String(url)) ? new Response("{}", { status: 500 }) : answer(url, init));
  render(<ConnectStep onOutcome={vi.fn()} onPick={vi.fn()} />);
  expect((await screen.findByTestId("setup-sub-openai")).textContent).toContain("Signed in as me@example.com");
  expect(screen.queryByTestId("setup-cli-version")).toBeNull();
  expect(screen.queryByTestId("setup-accounts")).toBeNull();
});
