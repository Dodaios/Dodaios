import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { loadLocaleChunk } from "@/i18n";
import { openExternalUrl } from "@/lib/openExternal";
import type { ColabStatus } from "@/lib/colabApi";
import { useEventStore } from "@/store/events";
import { SubscriptionsView } from "@/views/SubscriptionsView";
import { PLAN_FAMILIES, hasEnded } from "@/views/subscriptions/benefits";
import en from "@/i18n/locales/subscriptions/en.json";
import de from "@/i18n/locales/subscriptions/de.json";
import es from "@/i18n/locales/subscriptions/es.json";
import pt from "@/i18n/locales/subscriptions/pt.json";
import zh from "@/i18n/locales/subscriptions/zh.json";

vi.mock("@/lib/openExternal", async (original) => ({
  ...(await original<typeof import("@/lib/openExternal")>()),
  openExternalUrl: vi.fn(async () => true),
}));

const EMPTY = { balance: null, hourly: null, machines: null };
const READY: ColabStatus = {
  state: "ready",
  balance: 1874.25,
  hourly: 1.19,
  machines: [
    { name: "trainer", endpoint: "gpu-t4-s-1abc", hardware: "T4" },
    { name: "?", endpoint: "m-s-2def", hardware: "CPU" },
  ],
};
const FLOW = {
  flow_id: "f1", account_id: "google-colab", platform: "google-colab", label: "Google Colab",
  status: "awaiting_input", url: "https://accounts.google.com/o/oauth2/auth?x=1", code_expected: true,
  message: "", tail: "", finished: false,
};

let colab: ColabStatus;
let calls: { path: string; method: string; body: unknown }[];

beforeEach(async () => {
  await loadLocaleChunk("subscriptions", "en");
  colab = { state: "not_installed", ...EMPTY };
  calls = [];
  window.localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    const method = init?.method ?? "GET";
    calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    let body: unknown = { ok: true };
    if (path === "/api/colab") body = colab;
    if (path === "/api/colab/login-flow") body = { ok: true, flow: FLOW };
    if (path === "/api/agent-accounts") {
      body = { platforms: [{ platform: "codex", active_account: "codex:default", accounts: [{ id: "codex:default", connected: true }] }] };
    }
    if (path === "/api/colab/stop") colab = { ...READY, machines: [READY.machines![1]] };
    return new Response(JSON.stringify(body), { status: 200 });
  }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><SubscriptionsView /></QueryClientProvider>);
}
const posts = () => calls.filter((call) => call.method === "POST");

describe("the subscriptions page", () => {
  it("opens the provider's page and remembers what is in use", async () => {
    show();
    const row = await screen.findByTestId("benefit-google_credits");
    fireEvent.click(within(row).getByRole("button", { name: /Open/ }));
    expect(openExternalUrl).toHaveBeenCalledWith("https://developers.google.com/profile/help/benefits");

    fireEvent.click(within(row).getByRole("switch"));
    expect(screen.getByTestId("subscriptions-count").textContent).toMatch(/^1 of /);
    cleanup();
    show();
    const again = await screen.findByTestId("benefit-google_credits");
    expect(within(again).getByRole("switch").getAttribute("aria-checked")).toBe("true");
  });

  it("offers to connect only the plans without a sign-in", async () => {
    const setActiveSection = vi.fn();
    useEventStore.setState({ setActiveSection });
    show();
    await screen.findByText("Signed in");
    const connect = screen.getAllByRole("button", { name: "Connect" });
    expect(connect).toHaveLength(2);
    fireEvent.click(connect[0]);
    expect(setActiveSection).toHaveBeenCalledWith("apikeys");
  });

  it("drops an offer after its last day", () => {
    const offer = PLAN_FAMILIES[0].benefits.find((benefit) => benefit.endsOn)!;
    expect(hasEnded(offer, new Date(2027, 0, 9, 23, 59))).toBe(false);
    expect(hasEnded(offer, new Date(2027, 0, 10))).toBe(true);
  });
});

describe("Google Colab", () => {
  it("installs with one click and shows that it is being set up", async () => {
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Set up" }));
    expect(await screen.findByText("Setting up…")).toBeTruthy();
    expect(posts()).toEqual([{ path: "/api/clis/colab/install", method: "POST", body: { method: "uv" } }]);
  });

  it("signs in inside the app with a link and a code field", async () => {
    colab = { state: "signed_out", ...EMPTY };
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    expect((await screen.findByTestId("login-flow-url")).textContent).toBe(FLOW.url);
    expect(posts()[0].path).toBe("/api/colab/login-flow");
  });

  it("shows the units and stops a machine only after a second click", async () => {
    colab = READY;
    show();
    expect((await screen.findByTestId("colab-units")).textContent).toBe("1,874.3 units left · using 1.2 per hour");
    const [trainer, unnamed] = screen.getAllByTestId("colab-machine");
    expect(unnamed.textContent).toContain("Unnamed machine");
    fireEvent.click(within(trainer).getByRole("button", { name: "Stop: trainer" }));
    expect(posts()).toEqual([]);
    fireEvent.click(within(trainer).getByRole("button", { name: "Stop" }));
    await waitFor(() => expect(screen.getAllByTestId("colab-machine")).toHaveLength(1));
    expect(posts()).toEqual([{ path: "/api/colab/stop", method: "POST", body: { endpoint: "gpu-t4-s-1abc" } }]);
  });

  it("does not call an unreadable machine list empty", async () => {
    colab = { ...READY, machines: null };
    show();
    expect(await screen.findByText(/could not be listed/)).toBeTruthy();
    expect(screen.queryByText("No machine is running.")).toBeNull();
  });

  it("says on Windows that the command does not run there", async () => {
    colab = { state: "unsupported", ...EMPTY };
    show();
    expect(await screen.findByText(/macOS and Linux only/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Set up" })).toBeNull();
  });
});

describe("the texts", () => {
  const flat = (node: object, prefix = ""): [string, string][] =>
    Object.entries(node).flatMap(([key, value]) =>
      typeof value === "string" ? [[prefix + key, value] as [string, string]] : flat(value as object, `${prefix}${key}.`));
  const tokens = (text: string) => (text.match(/\{\w+\}/g) ?? []).sort();

  it.each([["de", de], ["es", es], ["pt", pt], ["zh", zh]])("%s has every key and token of English", (_lang, tree) => {
    const other = new Map(flat(tree));
    const english = flat(en);
    expect([...other.keys()].sort()).toEqual(english.map(([key]) => key).sort());
    for (const [key, text] of english) expect(tokens(other.get(key)!), key).toEqual(tokens(text));
  });

  it("exist for every benefit", () => {
    const keys = new Set(flat(en.subscriptions.benefit).map(([key]) => key));
    for (const benefit of PLAN_FAMILIES.flatMap((family) => family.benefits)) {
      expect(keys.has(benefit.id) && keys.has(`${benefit.id}_body`), benefit.id).toBe(true);
      expect(keys.has(`${benefit.id}_warning`), benefit.id).toBe(benefit.warning === true);
    }
  });
});
