import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { ComposerDraft, ProviderOption } from "@/store/agentChat";

const chunk = { ready: true, asked: [] as string[] };

let SUBSCRIPTION_CHANGED: typeof import("@/lib/providerFamilies").SUBSCRIPTION_CHANGED;
let connectSubscription: typeof import("@/lib/subscriptionLogin").connectSubscription;
let useSubscriptionLogins: typeof import("@/lib/subscriptionLogin").useSubscriptionLogins;
let useEventStore: typeof import("@/store/events").useEventStore;
let AgentModelPicker: typeof import("./ThreadPickers").AgentModelPicker;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/i18n", () => ({
    useT: () => (key: string) => key,
    useLocaleChunk: (name: string) => { chunk.asked.push(name); return chunk.ready; },
  }));
  ({ SUBSCRIPTION_CHANGED } = await import("@/lib/providerFamilies"));
  ({ connectSubscription, useSubscriptionLogins } = await import("@/lib/subscriptionLogin"));
  ({ useEventStore } = await import("@/store/events"));
  ({ AgentModelPicker } = await import("./ThreadPickers"));
});

afterAll(() => {
  vi.doUnmock("@/i18n");
  vi.resetModules();
});

const row = (id: string, runner: string, more: Partial<ProviderOption> = {}) => ({
  id, label: id, runner, family: id, cli_installed: true, connected: true,
  curated_models: [{ id: `${id}-model`, label: `${id} model` }], ...more,
}) as unknown as ProviderOption;

const codex = row("codex", "codex-cli");
const grok = row("grok-build", "grok-cli", { connected: false });

function openPicker(providers: ProviderOption[], options: { draft?: Partial<ComposerDraft>; locked?: string } = {}) {
  render(<AgentModelPicker providers={providers} liveModels={{}} onPick={vi.fn()}
    draft={{ provider: "codex", model: "codex-model", ...options.draft } as ComposerDraft}
    lockedProvider={options.locked ?? null} />);
  fireEvent.click(screen.getByTestId("thread-model-picker"));
}

const rail = (id: string) => screen.queryByTestId(`composer-model-rail-${id}`);

let connected: boolean;
let logins: number;
let disabled: string[];
let saved: string[][];

beforeEach(() => {
  connected = false;
  logins = 0;
  disabled = [];
  saved = [];
  chunk.ready = true;
  chunk.asked = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/grok-build/login") logins += 1;
    if (url === "/api/society/provider-prefs") {
      if (init?.method === "PUT") saved.push((JSON.parse(String(init.body)) as { disabled: string[] }).disabled);
      return new Response(JSON.stringify({ disabled, api_only: [], hidden_models: {} }));
    }
    return new Response(JSON.stringify(url.endsWith("/status") ? { connected, mode: "subscription" } : { ok: true }));
  }));
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  useSubscriptionLogins.setState({ steps: {} });
});

describe("connecting an agent from the model picker", () => {
  it("offers one button in place of a hint on every row", () => {
    openPicker([codex, grok]);
    expect(screen.queryByTestId("subscription-connect")).toBeNull();
    fireEvent.click(rail("grok-build")!);
    expect(screen.getByTestId("connect-agent-grok-build").textContent).toContain("providers_page.not_signed_in");
    expect(screen.getAllByTestId("subscription-connect")).toHaveLength(1);
    expect(screen.getByRole("option", { name: /grok-build model/ }).textContent).not.toContain("hint_connect_first");
    // A search result has no button above it, so it still says why it is off.
    fireEvent.change(screen.getByTestId("thread-model-picker-search"), { target: { value: "grok-build" } });
    expect(screen.getByRole("option", { name: /grok-build model/ }).textContent).toContain("hint_connect_first");
  });

  it("signs in to Devin right here", async () => {
    const devin = row("devin", "devin-cli", { connected: false });
    openPicker([codex, devin]);
    fireEvent.click(rail("devin")!);
    fireEvent.click(screen.getByTestId("subscription-connect"));
    await waitFor(() => expect(useSubscriptionLogins.getState().steps.devin).toBe("waiting"));
    expect(fetch).toHaveBeenCalledWith("/api/devin/login", { method: "POST" });
  });

  it("shows its words, never their keys: it loads them itself and waits for them", () => {
    chunk.ready = false;
    openPicker([codex, grok]);
    fireEvent.click(rail("grok-build")!);
    expect(chunk.asked).toContain("providers");
    expect(screen.queryByTestId("connect-agent-grok-build")).toBeNull();
  });

  it.each([
    ["on again when only the key was on", ["grok-build", "litellm"], [["litellm"]]],
    ["untouched when it is already on", ["litellm"], []],
    ["off when the whole company is off", ["grok-build", "grok"], []],
  ])("leaves the plan for the agents %s", async (_case, before, expected) => {
    vi.useFakeTimers();
    disabled = before;
    connected = true;
    const done = connectSubscription("grok_build", (key) => key);
    await act(async () => { await vi.advanceTimersByTimeAsync(2_600); });
    await done;
    expect(logins).toBe(0);
    expect(saved).toEqual(expected);
  });

  it("keeps the running sign-in while the picker is closed", async () => {
    openPicker([codex, grok]);
    fireEvent.click(rail("grok-build")!);
    fireEvent.click(screen.getByTestId("subscription-connect"));
    await waitFor(() => expect(useSubscriptionLogins.getState().steps.grok_build).toBe("waiting"));
    cleanup();
    openPicker([codex, grok]);
    fireEvent.click(rail("grok-build")!);
    expect(screen.getByTestId("connect-agent-grok-build").textContent).toContain("providers_page.login_waiting_terminal");
    expect((screen.getByTestId("subscription-connect") as HTMLButtonElement).disabled).toBe(true);
    expect(logins).toBe(1);
  });

  it("tells every model list once the login is there, and starts only one sign-in", async () => {
    vi.useFakeTimers();
    const changed = vi.fn();
    window.addEventListener(SUBSCRIPTION_CHANGED, changed);
    const first = connectSubscription("grok_build", (key) => key);
    await connectSubscription("grok_build", (key) => key);
    await vi.advanceTimersByTimeAsync(0);
    expect(logins).toBe(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(2_600); });
    expect(changed).not.toHaveBeenCalled();
    connected = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(2_600); });
    await first;
    window.removeEventListener(SUBSCRIPTION_CHANGED, changed);
    expect(changed).toHaveBeenCalledTimes(1);
    expect(useSubscriptionLogins.getState().steps.grok_build).toBeUndefined();
  });

  it("releases the button and explains when sign-in expires", async () => {
    vi.useFakeTimers();
    const toast = vi.spyOn(useEventStore.getState(), "pushToast");
    const done = connectSubscription("grok_build", (key) => key);
    await vi.advanceTimersByTimeAsync(180_001);
    await done;
    expect(toast).toHaveBeenCalledWith("error", "plugins_view.err_timeout");
    expect(useSubscriptionLogins.getState().steps.grok_build).toBeUndefined();
    toast.mockRestore();
  });

  it("leads to the API Keys page when the CLI is missing or a key is needed", () => {
    const setActiveSection = vi.spyOn(useEventStore.getState(), "setActiveSection");
    openPicker([codex, row("grok-build", "grok-cli", { connected: false, cli_installed: false }),
      row("gemini", "api", { connected: false, cli_installed: null })]);
    for (const id of ["grok-build", "gemini"]) {
      fireEvent.click(rail(id)!);
      expect(screen.queryByTestId("subscription-connect")).toBeNull();
      expect(screen.getByTestId("connect-agent-open-keys")).toBeTruthy();
    }
    fireEvent.click(screen.getByTestId("connect-agent-open-keys"));
    expect(setActiveSection).toHaveBeenCalledWith("apikeys");
    setActiveSection.mockRestore();
  });

  it("does not sign in this computer for a thread on another one", () => {
    openPicker([codex, grok], { draft: { computerId: "server" } });
    fireEvent.click(rail("grok-build")!);
    expect(screen.queryByTestId("subscription-connect")).toBeNull();
  });
});

describe("a CLI that became part of another", () => {
  const cursor = (more: Partial<ProviderOption>) => row("cursor", "cursor-cli", { successor: "grok-build", ...more });

  it("is not offered to someone who does not have it", () => {
    openPicker([codex, grok, cursor({ connected: false, cli_installed: false })]);
    expect(rail("cursor")).toBeNull();
    expect(rail("grok-build")).not.toBeNull();
  });

  it("stays for an installed CLI", () => {
    openPicker([codex, cursor({})]);
    expect(rail("cursor")).not.toBeNull();
  });

  it("stays for a thread that runs on it", () => {
    openPicker([codex, cursor({ connected: false, cli_installed: false })],
      { draft: { provider: "cursor", model: "cursor-model" }, locked: "cursor" });
    expect(rail("cursor")).not.toBeNull();
  });
});
