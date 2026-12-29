/**
 * The provider page: a Live calls tab on the realtime providers (GPT-Live and
 * the rest), and an Agents tab
 * with one entry per company — any number on at once, each reached by its
 * subscription or its key — beside the selected company's settings.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/hooks/useVoiceMode", () => ({
  useVoiceMode: () => ({
    realtimeAvailable: true,
    statusKnown: true,
    isLoading: false,
    sessionActive: false,
  }),
}));

// The sections below the providers own their data sources and have their own
// tests; here they only need to stay out of the way.
vi.mock("@/components/AgentAccountsPanel", () => ({ AgentAccountsPanel: () => null }));
// GPT-Live's own form has its own tests; here it only has to place the key row.
vi.mock("@/components/providers/LiveProfile", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/providers/LiveProfile")>()),
  LiveProfile: ({ keyField }: { keyField?: React.ReactNode }) => <div data-testid="live-profile">{keyField}</div>,
}));

import { useStatusLightStore } from "@/components/layout/statusLightStore";
import { _resetProvidersCacheForTests } from "@/hooks/useProviders";
import { clearApiKeysTabRequest, requestApiKeysTab } from "@/lib/apiKeysTab";
import { ApiKeysView } from "@/views/ApiKeysView";

const PROVIDERS = [
  { id: "claude-api", label: "Claude (API-Key)", tier: "brain", auth_mode: "api_key", secret_keys: ["anthropic_api_key"], secrets_set: {}, configured: false, active: false, billing: "api" },
  { id: "claude-cli", label: "Claude (Anthropic subscription)", tier: "brain", auth_mode: "claude_cli", secret_keys: [], secrets_set: {}, configured: true, active: false, billing: "subscription" },
  { id: "gemini", label: "Google Gemini", tier: "brain", auth_mode: "api_key", secret_keys: ["gemini_api_key"], secrets_set: { gemini_api_key: true }, configured: true, active: false, billing: "api" },
  { id: "openai-live", label: "GPT-Live", tier: "realtime", configuration_surface: "live", auth_mode: "api_key", secret_keys: [], secrets_set: {}, configured: true, active: false, billing: "api" },
  { id: "gemini-live", label: "Gemini Live", tier: "realtime", auth_mode: "api_key", secret_keys: ["realtime_gemini_api_key"], secrets_set: {}, configured: true, active: true, billing: "api" },
  { id: "grok-realtime", label: "xAI Grok Live", tier: "realtime", auth_mode: "api_key", secret_keys: ["grok_api_key"], secrets_set: { grok_api_key: true }, configured: true, active: false, billing: "api" },
  { id: "openai-tts", label: "OpenAI TTS", tier: "tts", auth_mode: "api_key", secret_keys: ["openai_api_key"], secrets_set: { openai_api_key: true }, configured: true, active: true, billing: "api" },
].map((p) => ({ dashboard_url: null, login_cli: null, install_hint: null, credential_path_hint: null, cli_installed: null, credential_help: null, signup_url: null, alt_credential: null, ...p }));

const FAMILIES = [
  {
    id: "claude-api", label: "Anthropic", logo_id: "claude-api", local: false,
    key_slot: "anthropic_api_key", key_present: false, separate_keys: [],
    dashboard_url: "https://console.anthropic.com/settings/keys", signup_url: null,
    subscription: { kind: "claude_cli", provider_id: "claude-cli", label: "Claude (Anthropic subscription)" },
    provider_ids: ["claude-api", "claude-cli"], hidden_ids: [], agent_ids: ["claude-api", "claude-cli"],
  },
  {
    id: "gemini", label: "Google Gemini", logo_id: "gemini", local: false,
    key_slot: "gemini_api_key", key_present: true,
    separate_keys: [{ slot: "realtime_gemini_api_key", surface: "live_voice" }],
    dashboard_url: null, signup_url: null, subscription: null,
    provider_ids: ["gemini", "gemini-live"], hidden_ids: [], agent_ids: ["gemini", "gemini-live"],
  },
];

const AGENTS = {
  configured: true, enabled: true, binary_path: "", binary_detected: null, version_pin: null,
  time_cap_min: null, concurrency: null, state_dir_root: null, brain_primary: "gemini",
  provider_slug: null, model_override: null, sub_model_override: "", model_resolved: null,
  mapping: [
    { jarvis: "claude-api", label: "Claude", key_set: true, is_active_brain: false, billing: "subscription_or_api" },
    { jarvis: "openai", label: "OpenAI", key_set: false, is_active_brain: false, billing: "api" },
    { jarvis: "gemini", label: "Google Gemini", key_set: true, is_active_brain: true, billing: "api" },
  ],
};

const CLAUDE_STATUS = {
  installed: true, connected: true, mode: "subscription", message: "Connected",
  user_email: "me@example.com", account_label: "Claude Max", subscription_type: "max",
  version: "2.1.0", binary_path: "/usr/bin/claude",
};

const CATALOG = {
  providers: [
    {
      id: "claude-api", label: "Claude", family: "claude", runner: "claude-cli", models_source: "curated",
      curated_models: [{ id: "opus", label: "Opus" }, { id: "sonnet", label: "Sonnet" }],
      default_model: "", keyless: false, native_resume: true, effort_levels: [], default_effort: "",
      permission_modes: [], default_permission_mode: "", cli_installed: true, enabled: true, hidden_models: [],
    },
  ],
  default_cwd: "",
  shell: "",
};

const LIVE = {
  profile: {
    auth_mode: "api_key", model: "gpt-live-1", voice: "gleam", backend_model: "", reasoning_effort: "medium",
    web_search: true, instructions: "", backend_instructions: "", configured: false,
  },
  key_ready: false, active: false, agent_configured: false,
};

let calls: { url: string; method: string; body: unknown }[] = [];
let prefs: { disabled: string[]; api_only: string[]; hidden_models: Record<string, string[]> };
let routeOverrides: {
  providers?: unknown;
  families?: unknown;
  agents?: unknown;
  inventory?: unknown;
  serverModels?: unknown;
  geminiAccess?: () => { ok: boolean; status: number; body: unknown };
};

beforeEach(() => {
  calls = [];
  prefs = { disabled: [], api_only: [], hidden_models: {} };
  routeOverrides = {};
  clearApiKeysTabRequest();
  useStatusLightStore.setState({ light: null, error: false });
  _resetProvidersCacheForTests();
  const routes: Record<string, unknown | (() => unknown)> = {
    "/api/providers/families": () => routeOverrides.families ?? { families: FAMILIES },
    "/api/providers/section-health": { sections: {}, checked_at: 0, cached: false },
    "/api/providers/ollama/local-models/inventory": () => routeOverrides.inventory ?? { models: [] },
    "/api/providers/openrouter/models": {
      source: "live", current_model: "vendor/legacy:free",
      models: [{ id: "vendor/legacy:free", label: "Legacy" }, { id: "hidden", label: "Hidden" }, { id: "custom:free", label: "Current" }],
    },
    "/api/providers/openrouter/test": {
      provider: "openrouter", model: "vendor/legacy:free", status: "model_unavailable",
      detail: "HTTP 400 · Nvidia · DEPRECATED function cannot be invoked.", integration_ok: true,
    },
    "/api/providers/openrouter/model": { ok: true, provider: "openrouter", model: "custom:free" },
    "/api/providers/ollama/test": { provider: "ollama", status: "ok", latency_ms: 25, integration_ok: true },
    "/api/providers/ollama/ollama-runtime": { status: { installed: true, running: false }, install: { running: false } },
    "/api/jarvis-agent/model": { ok: true },
    "/api/providers/local-openai/models": () => routeOverrides.serverModels ?? { source: "live", models: [] },
    "/api/providers/local-openai/base-url": { base_url: "http://localhost:8000" },
    "/api/providers": () => routeOverrides.providers ?? { providers: PROVIDERS },
    "/api/jarvis-agent/status": () => routeOverrides.agents ?? AGENTS,
    "/api/jarvis-agent/switch": { ok: true },
    "/api/brain/switch": { ok: true },
    "/api/realtime/switch": { ok: true, restart_required: false },
    "/api/claude/status": CLAUDE_STATUS,
    "/api/codex/status": null,
    "/api/secrets/": { ok: true, key: "x", written: ["anthropic_api_key"] },
    "/api/society/provider-prefs": () => ({ ...prefs }),
    "/api/agent-chat/catalog": CATALOG,
    "/api/live/profile": LIVE,
    "/api/voice/gemini/access": { mode: "api_key", installed: true },
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (method === "PUT" && url === "/api/society/provider-prefs") {
        Object.assign(prefs, JSON.parse(String(init?.body)));
      }
      if (url.startsWith("/api/voice/gemini/access") && routeOverrides.geminiAccess) {
        const res = routeOverrides.geminiAccess();
        return { ok: res.ok, status: res.status, json: async () => res.body, text: async () => "" } as Response;
      }
      const match = Object.keys(routes)
        .sort((a, b) => b.length - a.length)
        .find((prefix) => url.startsWith(prefix));
      const route = match ? routes[match] : {};
      const body = typeof route === "function" ? route() : route;
      const ok = body !== null;
      return { ok, status: ok ? 200 : 404, json: async () => body ?? {}, text: async () => "" } as Response;
    }),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ApiKeysView />
    </QueryClientProvider>,
  );
}

function openAgents() {
  fireEvent.click(screen.getByRole("tab", { name: "Agents" }));
}

beforeEach(() => {
  try {
    // Most tests start on Live calls and switch over; the default is tested below.
    localStorage.setItem("jarvis.apikeys.tab", "voice");
  } catch {
    /* no storage in this environment */
  }
});

describe("ApiKeysView — Live calls", () => {
  it("keeps the Google subscription and API key inside Gemini's Access row and auto-saves access changes", async () => {
    renderPage();
    const voice = await screen.findByTestId("apikeys-voice");
    const chooser = await within(voice).findByTestId("gemini-live-access");
    expect(within(chooser).getByRole("radio", { name: "API key" }).getAttribute("aria-checked")).toBe("true");
    fireEvent.click(within(chooser).getByRole("radio", { name: "Subscription" }));
    expect(within(voice).queryByText("Talk with Antigravity")).toBeNull();
    expect(within(voice).queryByRole("button", { name: /^Test$/i })).toBeNull();
    expect(within(voice).queryByRole("button", { name: /^Set active$/i })).toBeNull();
    await waitFor(() => expect(calls.find((c) => c.url === "/api/realtime/switch")?.body)
      .toMatchObject({ provider: "gemini-live", gemini_access: "subscription", persist: true }));
    expect(within(voice).queryByRole("button", { name: "Save and use Gemini Live" })).toBeNull();
    expect(within(voice).queryByRole("button", { name: "Open Gemini Live" })).toBeNull();
    fireEvent.click(within(chooser).getByRole("radio", { name: "API key" }));
    await waitFor(() => expect(calls.filter((c) => c.url === "/api/realtime/switch").at(-1)?.body)
      .toMatchObject({ provider: "gemini-live", gemini_access: "api_key" }));
    fireEvent.click(within(voice).getByTestId("live-model-picker"));
    fireEvent.click(await screen.findByRole("option", { name: "GPT-Live" }));
    expect(within(voice).queryByTestId("gemini-live-access")).toBeNull();
    expect(within(voice).queryByText("Talk with Antigravity")).toBeNull();
  });

  it("auto-saves Gemini Live API-key mode when /api/voice/gemini/access returns 404 on an older backend", async () => {
    routeOverrides.geminiAccess = () => ({ ok: false, status: 404, body: { detail: "Not Found" } });
    routeOverrides.providers = { providers: PROVIDERS.map((p) => (p.id === "gemini-live" ? { ...p, active: false } : p)) };
    renderPage();
    const voice = await screen.findByTestId("apikeys-voice");
    fireEvent.click(await within(voice).findByTestId("live-model-picker"));
    fireEvent.click(await screen.findByRole("option", { name: "Gemini Live" }));
    const chooser = await within(voice).findByTestId("gemini-live-access");
    expect(within(voice).queryByRole("alert")).toBeNull();
    await waitFor(() => {
      const switchCall = calls.find((c) => c.url === "/api/realtime/switch");
      expect(switchCall?.body).toEqual({ provider: "gemini-live", persist: true, accept_experimental: false });
    });
    // Switching to Subscription on an older backend asks for a restart instead of allowing an unsupported save.
    fireEvent.click(within(chooser).getByRole("radio", { name: "Subscription" }));
    expect(within(voice).getByText("Restart required to take effect.")).toBeTruthy();
    expect(calls.filter((c) => c.url === "/api/realtime/switch")).toHaveLength(1);
  });

  it("offers an inline retry button when /api/voice/gemini/access fails with a server error", async () => {
    let fail = true;
    routeOverrides.geminiAccess = () => (fail
      ? { ok: false, status: 503, body: { detail: "Unavailable" } }
      : { ok: true, status: 200, body: { mode: "api_key", installed: true } });
    renderPage();
    const voice = await screen.findByTestId("apikeys-voice");
    const alert = await within(voice).findByRole("alert");
    expect(alert.textContent).toContain("The saved access could not be loaded");
    fail = false;
    fireEvent.click(within(alert).getByRole("button", { name: /retry/i }));
    await waitFor(() => expect(within(voice).queryByRole("alert")).toBeNull());
    expect(within(voice).getByText("Saved & active")).toBeTruthy();
  });

  it("opens on live calls with the GPT-Live pane and one OpenAI key row", async () => {
    renderPage();
    const voice = await screen.findByTestId("apikeys-voice");
    fireEvent.click(await within(voice).findByTestId("live-model-picker"));
    fireEvent.click(await screen.findByRole("option", { name: "GPT-Live" }));
    expect(within(voice).getByTestId("live-profile")).toBeTruthy();
    expect(await within(voice).findByTestId("voice-key")).toBeTruthy();
  });

  it("has only the two tabs, Agents first", async () => {
    renderPage();
    await screen.findByTestId("apikeys-voice");
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Agents", "Live calls"]);
  });

  it("has no engine switch and no pipeline steps: calls always run on realtime", async () => {
    renderPage();
    const voice = await screen.findByTestId("apikeys-voice");
    await within(voice).findByTestId("provider-row-gemini-live");
    expect(screen.queryByTestId("voice-engine-switch")).toBeNull();
    expect(screen.queryByTestId("voice-pipeline")).toBeNull();
    expect(voice.textContent).not.toMatch(/pipeline/i);
    // The brain answers typed messages; it is not picked on the voice tab.
    expect(within(voice).queryByTestId("provider-row-gemini")).toBeNull();
  });

  it("lists every realtime provider, Grok with the xAI mark, and auto-switches calls to it on selection", async () => {
    renderPage();
    const realtime = await screen.findByTestId("voice-realtime");
    expect(await within(realtime).findByTestId("provider-row-gemini-live")).toBeTruthy();
    fireEvent.click(within(realtime).getByTestId("live-model-picker"));
    fireEvent.click(await screen.findByRole("option", { name: "xAI Grok Live" }));
    const grok = await within(realtime).findByTestId("provider-row-grok-realtime");
    expect(grok.textContent).toContain("xAI Grok Live");
    expect(within(grok).getByTestId("provider-logo-grok-realtime").getAttribute("data-family")).toBe("xai");
    expect(within(realtime).queryByTestId("provider-row-gemini-live")).toBeNull();
    await waitFor(() => {
      const sw = calls.find((call) => call.method === "POST" && call.url === "/api/realtime/switch");
      expect(sw?.body).toMatchObject({ provider: "grok-realtime", persist: true });
    });
    expect(calls.some((call) => call.url.startsWith("/api/settings/voice-mode") && call.method === "PUT")).toBe(false);
  });

  it("omits read-aloud providers from Live calls", async () => {
    renderPage();
    await screen.findByTestId("provider-row-gemini-live");
    expect(screen.queryByTestId("voice-read-aloud")).toBeNull();
    fireEvent.click(screen.getByTestId("live-model-picker"));
    expect(screen.queryByRole("option", { name: "OpenAI TTS" })).toBeNull();
  });

  it("shows the gateway model and failure, then lets the user pin a visible model", async () => {
    const id = "openrouter";
    prefs.hidden_models = { [id]: ["hidden"] };
    routeOverrides.providers = { providers: [{
      ...PROVIDERS[2], id, label: "OpenRouter", gateway_model_picker: true,
      secret_keys: ["openrouter_api_key"], secrets_set: { openrouter_api_key: true },
    }] };
    routeOverrides.families = { families: [{
      ...FAMILIES[1], id, logo_id: id, label: "OpenRouter", key_slot: "openrouter_api_key",
      provider_ids: [id], agent_ids: [id], separate_keys: [],
    }] };
    routeOverrides.agents = { ...AGENTS, mapping: [{ ...AGENTS.mapping[2], jarvis: id, label: "OpenRouter" }] };
    requestApiKeysTab("agents", null, id);
    renderPage();
    const panel = within(await screen.findByTestId("agent-provider-detail-openrouter"));
    await panel.findByText("Legacy");
    expect(calls.filter((c) => c.url.endsWith("/test") || c.url.endsWith("/model"))).toEqual([]);
    fireEvent.click(panel.getByRole("button", { name: "Test" }));
    const result = await panel.findByTestId("provider-test-result-openrouter");
    expect(result.textContent).toContain("vendor/legacy:free");
    expect(result.textContent).toContain("HTTP 400 · Nvidia");
    fireEvent.click(panel.getByRole("button", { name: "Model" }));
    expect(panel.queryByText("Hidden")).toBeNull();
    fireEvent.click(panel.getByText("Current"));
    await waitFor(() => expect(panel.queryByTestId("provider-test-result-openrouter")).toBeNull());
    expect(calls.find((c) => c.method === "PUT" && c.url.endsWith("/openrouter/model"))?.body)
      .toEqual({ model: "custom:free", persist: true });
  });

  it("opens on Agents the first time", async () => {
    localStorage.removeItem("jarvis.apikeys.tab");
    renderPage();
    expect(await screen.findByTestId("apikeys-agents")).toBeTruthy();
  });

  it("does not falsely treat Gemini Live subscription readiness as an API key", async () => {
    routeOverrides.geminiAccess = () => ({ ok: true, status: 200, body: { mode: "subscription", installed: true } });
    routeOverrides.providers = {
      providers: PROVIDERS.map((p) => (
        p.id === "gemini-live"
          ? { ...p, configured: true, active: true, secrets_set: { realtime_gemini_api_key: false }, secrets_effective: { realtime_gemini_api_key: false } }
          : p
      )),
    };
    renderPage();
    const voice = await screen.findByTestId("apikeys-voice");
    const chooser = await within(voice).findByTestId("gemini-live-access");
    expect(within(chooser).getByRole("radio", { name: "Subscription" }).getAttribute("aria-checked")).toBe("true");

    fireEvent.click(within(chooser).getByRole("radio", { name: "API key" }));
    expect(calls.some((c) => c.url === "/api/realtime/switch")).toBe(false);
    const saveBtn = await within(voice).findByRole("button", { name: "Save and use Gemini Live" });
    expect((saveBtn as HTMLButtonElement).disabled).toBe(true);
  });

  it("shows a disabled save action when picking Gemini Live without an API key", async () => {
    routeOverrides.providers = {
      providers: PROVIDERS.map((p) => {
        if (p.id === "gemini-live") {
          return { ...p, configured: false, active: false, secrets_set: { realtime_gemini_api_key: false }, secrets_effective: { realtime_gemini_api_key: false } };
        }
        if (p.id === "openai-live") return { ...p, active: true };
        return p;
      }),
    };
    renderPage();
    const voice = await screen.findByTestId("apikeys-voice");
    fireEvent.click(await within(voice).findByTestId("live-model-picker"));
    fireEvent.click(await screen.findByRole("option", { name: "Gemini Live" }));
    await within(voice).findByTestId("gemini-live-access");
    const saveBtn = await within(voice).findByRole("button", { name: "Save and use Gemini Live" });
    expect((saveBtn as HTMLButtonElement).disabled).toBe(true);
    expect(calls.some((c) => c.url === "/api/realtime/switch")).toBe(false);
  });
});

describe("ApiKeysView — Agents", () => {
  it("shows a server URL on a keyed gateway that declares a host", async () => {
    routeOverrides.providers = {
      providers: [
        ...PROVIDERS,
        {
          id: "litellm", label: "LiteLLM", tier: "brain", auth_mode: "api_key",
          secret_keys: ["litellm_api_key"], secrets_set: { litellm_api_key: true }, configured: true,
          active: false, billing: "api", supports_base_url: true,
          default_base_url: "http://localhost:4000/v1", base_url: null,
        },
      ],
    };
    routeOverrides.families = {
      families: [
        ...FAMILIES,
        {
          id: "litellm", label: "LiteLLM", logo_id: "litellm", local: false,
          key_slot: "litellm_api_key", key_present: true, separate_keys: [],
          dashboard_url: "https://docs.litellm.ai/docs/proxy/virtual_keys", signup_url: null,
          subscription: null, provider_ids: ["litellm"], hidden_ids: [], agent_ids: ["litellm"],
        },
      ],
    };
    routeOverrides.agents = {
      ...AGENTS,
      mapping: [
        ...AGENTS.mapping,
        { jarvis: "litellm", label: "LiteLLM", key_set: true, keyless: false, is_active_brain: false, billing: "api" },
      ],
    };

    renderPage();
    await screen.findByTestId("apikeys-voice");
    openAgents();
    fireEvent.click(within(await screen.findByTestId("agent-provider-litellm")).getByRole("button", { name: "LiteLLM" }));

    const detail = await screen.findByTestId("agent-provider-detail-litellm");
    const url = within(detail).getByRole("textbox", { name: "Server URL" });
    expect((url as HTMLInputElement).placeholder).toBe("http://localhost:4000/v1");
    fireEvent.change(url, { target: { value: "https://llm.example/v1" } });
    fireEvent.click(within(detail).getByTestId("provider-base-url-save"));
    await waitFor(() => {
      const save = calls.find((call) => call.method === "PUT" && call.url === "/api/providers/litellm/base-url");
      expect(save?.body).toEqual({ base_url: "https://llm.example/v1" });
    });
  });

  async function openLocalProviders({ active = false, serverUrl = null }: { active?: boolean; serverUrl?: string | null } = {}) {
    routeOverrides.providers = {
      providers: [
        ...PROVIDERS,
        {
          id: "remote-compatible", label: "Remote compatibility endpoint", tier: "brain", auth_mode: "api_key",
          secret_keys: ["remote_compatible_api_key"], secrets_set: { remote_compatible_api_key: false }, configured: false,
          active: false, billing: "api", supports_base_url: true, default_base_url: null, base_url: null,
        },
        {
          id: "ollama", label: "Ollama", tier: "brain", auth_mode: "none", secret_keys: [], secrets_set: {},
          configured: true, active, billing: "local", supports_base_url: true, supports_model_pull: true,
          default_base_url: "http://localhost:11434", base_url: null,
        },
        {
          id: "local-openai", label: "Local server (OpenAI-compatible)", tier: "brain", auth_mode: "none",
          secret_keys: ["local_openai_api_key"], secrets_set: { local_openai_api_key: false }, configured: false,
          active: false, billing: "local", supports_base_url: true, default_base_url: null, base_url: serverUrl,
        },
      ],
    };
    routeOverrides.families = {
      families: [
        ...FAMILIES,
        {
          id: "local", label: "On this computer", logo_id: "local-openai", local: true,
          key_slot: null, key_present: false, separate_keys: [], dashboard_url: null, signup_url: null,
          subscription: null, provider_ids: ["ollama", "local-openai"], hidden_ids: [], agent_ids: ["ollama", "local-openai"],
        },
      ],
    };
    routeOverrides.agents = {
      ...AGENTS,
      brain_primary: active ? "ollama" : AGENTS.brain_primary,
      mapping: [
        ...AGENTS.mapping.map((row) => active ? { ...row, is_active_brain: false } : row),
        { jarvis: "ollama", label: "Ollama", key_set: false, keyless: true, is_active_brain: active, billing: "local" },
        { jarvis: "local-openai", label: "Local server (OpenAI-compatible)", key_set: false, keyless: true, is_active_brain: false, billing: "local" },
      ],
    };

    renderPage();
    await screen.findByTestId("apikeys-voice");
    openAgents();
    fireEvent.click(within(await screen.findByTestId("agent-provider-local")).getByRole("button", { name: "On this computer" }));

    return screen.findByTestId("agent-provider-detail-local");
  }

  const installed = {
    models: [
      { name: "qwen3:8b", size_bytes: 5 * 1024 ** 3, capabilities: ["completion", "tools"] },
      { name: "custom:latest", size_bytes: 0, capabilities: [] },
      { name: "embed:latest", size_bytes: 0, capabilities: ["embedding"] },
    ],
  };

  it("shows only installed Ollama models, keeps their switches separate and tests the native server", async () => {
    routeOverrides.inventory = installed;
    prefs.hidden_models = { ollama: ["other:latest"], gemini: ["other"] };
    const local = within(await openLocalProviders());
    const panel = within(local.getByTestId("local-provider-ollama"));
    const toggle = await panel.findByRole("switch", { name: "qwen3:8b" });
    expect(panel.getByText("5.0 GB")).toBeTruthy();
    expect(panel.getByText("embed:latest")).toBeTruthy();
    expect(panel.getByText("No tools")).toBeTruthy();
    expect(panel.queryByRole("switch", { name: "embed:latest" })).toBeNull();
    expect(panel.queryByTestId("local-openai-key-input")).toBeNull();
    expect(panel.queryByTestId("agent-default-model-ollama")).toBeNull();
    expect(calls.some(({ url }) => url.includes("/local-openai/models") || url.includes("/pullable-models"))).toBe(false);

    fireEvent.click(toggle);
    await waitFor(() => expect(toggle.getAttribute("aria-checked")).toBe("false"));
    expect(prefs.hidden_models).toEqual({ ollama: ["other:latest", "qwen3:8b"], gemini: ["other"] });
    fireEvent.click(panel.getByRole("button", { name: "Turn all off" }));
    fireEvent.click(await panel.findByRole("button", { name: "Turn all on" }));
    await waitFor(() => expect(toggle.getAttribute("aria-checked")).toBe("true"));
    expect(prefs.hidden_models).toEqual({ ollama: ["other:latest"], gemini: ["other"] });
    expect(calls.some(({ url }) => url === "/api/jarvis-agent/switch")).toBe(false);

    fireEvent.click(panel.getByRole("button", { name: "Test" }));
    expect((await panel.findByTestId("provider-test-result-ollama")).textContent).toContain("25 ms");
    fireEvent.click(panel.getByTestId("agent-make-default-ollama"));
    await waitFor(() => expect(calls.find(({ url }) => url === "/api/jarvis-agent/switch")?.body)
      .toEqual({ provider: "ollama", persist: true }));
  });

  it("offers only visible tool-capable or unprobed models for the active local worker", async () => {
    routeOverrides.inventory = installed;
    prefs.hidden_models = { ollama: ["custom:latest"] };
    await openLocalProviders({ active: true });
    fireEvent.click(await screen.findByTestId("agent-default-model-ollama"));
    expect(screen.queryByRole("option", { name: "embed:latest" })).toBeNull();
    expect(screen.queryByRole("option", { name: "custom:latest" })).toBeNull();
    fireEvent.click(await screen.findByRole("option", { name: "qwen3:8b" }));
    await waitFor(() => expect(calls.find(({ url }) => url === "/api/jarvis-agent/model")?.body)
      .toEqual({ model: "qwen3:8b", persist: true }));
  });

  it("distinguishes an unreachable Ollama server from an empty one and refreshes after external pulls", async () => {
    routeOverrides.inventory = { error: "offline", models: [] };
    const panel = within(within(await openLocalProviders()).getByTestId("local-provider-ollama"));
    expect((await panel.findByRole("alert")).textContent).toContain("Could not load models");
    expect(calls.filter(({ url }) => url.endsWith("/local-models/inventory"))).toHaveLength(1);
    routeOverrides.inventory = { models: [] };
    fireEvent.click(panel.getByRole("button", { name: "Refresh" }));
    expect(await panel.findByText(/No models installed yet/)).toBeTruthy();
    expect((panel.getByTestId("agent-make-default-ollama") as HTMLButtonElement).disabled).toBe(true);
    routeOverrides.inventory = installed;
    fireEvent.click(screen.getByTestId("providers-refresh"));
    expect(await panel.findByRole("switch", { name: "qwen3:8b" })).toBeTruthy();
    expect(calls.filter(({ url }) => url.endsWith("/inventory?refresh=true"))).toHaveLength(2);
    fireEvent.click(panel.getByRole("button", { name: "Test" }));
    await panel.findByTestId("provider-test-result-ollama");
    routeOverrides.inventory = { error: "offline", models: [] };
    fireEvent.click(panel.getByRole("button", { name: "Refresh" }));
    await panel.findByRole("alert");
    expect(panel.queryByTestId("provider-test-result-ollama")).toBeNull();
    expect(panel.queryByRole("switch", { name: "qwen3:8b" })).toBeNull();
  });

  it("does not substitute cached server models for an unreachable compatible endpoint", async () => {
    routeOverrides.serverModels = { source: "cache", models: [{ id: "old-model", label: "Old model" }] };
    const local = within(await openLocalProviders({ serverUrl: "http://localhost:8000" }));
    const server = within(local.getByTestId("local-provider-local-openai"));
    expect((await server.findByRole("alert")).textContent).toContain("Could not load models");
    expect(server.queryByText("Old model")).toBeNull();
    routeOverrides.serverModels = { source: "live", models: [{ id: "new-model", label: "New model" }] };
    fireEvent.click(server.getByRole("button", { name: "Refresh" }));
    expect(await server.findByRole("switch", { name: "New model" })).toBeTruthy();
    expect(within(local.getByTestId("local-provider-ollama")).queryByText("New model")).toBeNull();
  });

  it("shows and saves the local OpenAI-compatible server URL and optional key", async () => {
    const detail = within(await openLocalProviders()).getByTestId("local-provider-local-openai");
    const url = within(detail).getByRole("textbox", { name: "Server URL" });
    fireEvent.change(url, { target: { value: "http://localhost:8000/v1" } });
    fireEvent.click(within(detail).getByTestId("provider-base-url-save"));
    await waitFor(() => {
      const save = calls.find((call) => call.method === "PUT" && call.url === "/api/providers/local-openai/base-url");
      expect(save?.body).toEqual({ base_url: "http://localhost:8000/v1" });
    });

    expect(within(detail).getByText("Local provider — runs without credentials. The key below is optional, only for servers that enforce one (e.g. vLLM --api-key).")).toBeTruthy();
    fireEvent.change(within(detail).getByTestId("local-openai-key-input"), { target: { value: "local-test-key" } });
    fireEvent.click(within(detail).getByTestId("local-openai-key-save"));
    await waitFor(() => {
      const save = calls.find((call) => call.method === "POST" && call.url === "/api/secrets/local_openai_api_key");
      expect(save?.body).toEqual({ value: "local-test-key", scope: "everywhere" });
    });
  });

  it("lists each company once with its subscription account", async () => {
    renderPage();
    await screen.findByTestId("apikeys-voice");
    openAgents();
    const claude = await screen.findByTestId("agent-provider-claude-api");
    expect(claude.textContent).toContain("Anthropic");
    expect(claude.textContent).toContain("me@example.com · Claude Max");
    expect(claude.textContent).toContain("v2.1.0");
    expect(await screen.findByTestId("agent-provider-gemini")).toBeTruthy();
  });

  it("turns several companies on at once instead of switching between them", async () => {
    Object.assign(prefs, { disabled: ["claude-api"], api_only: [] });
    renderPage();
    await screen.findByTestId("apikeys-voice");
    openAgents();
    const claude = await screen.findByTestId("agent-provider-claude-api");
    const gemini = await screen.findByTestId("agent-provider-gemini");
    await waitFor(() => expect(within(gemini).getByRole("switch").getAttribute("aria-checked")).toBe("true"));
    await waitFor(() => expect((within(claude).getByRole("switch") as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(within(claude).getByRole("switch"));
    await waitFor(() => {
      const put = calls.find((c) => c.method === "PUT" && c.url === "/api/society/provider-prefs");
      expect(put?.body).toEqual({ disabled: [] });
    });
    // Gemini stays the default worker; turning Claude on never turns it off.
    expect(calls.some((c) => c.url === "/api/jarvis-agent/switch")).toBe(false);
  });

  it("switches a company between its subscription and its key in one place", async () => {
    renderPage();
    await screen.findByTestId("apikeys-voice");
    openAgents();
    fireEvent.click(await screen.findByRole("button", { name: "Anthropic" }));
    const access = await screen.findByTestId("agent-provider-access");
    await waitFor(() =>
      expect(within(access).getByRole("radio", { name: "Subscription" }).getAttribute("aria-checked")).toBe("true"),
    );
    expect(screen.queryByTestId("provider-key-input")).toBeNull();
    fireEvent.click(within(access).getByRole("radio", { name: "API key" }));
    await waitFor(() => {
      const put = calls.find((c) => c.method === "PUT" && c.url === "/api/society/provider-prefs");
      expect(put?.body).toEqual({ api_only: ["claude-api"], disabled: [] });
    });
  });

  it("saves one key for the whole company", async () => {
    Object.assign(prefs, { disabled: [], api_only: ["claude-api"] });
    renderPage();
    await screen.findByTestId("apikeys-voice");
    openAgents();
    fireEvent.click(await screen.findByRole("button", { name: "Anthropic" }));
    const input = await screen.findByTestId("provider-key-input");
    fireEvent.change(input, { target: { value: "sk-ant-api03-test" } });
    fireEvent.click(screen.getByTestId("provider-key-save"));
    await waitFor(() => {
      const save = calls.find((c) => c.method === "POST" && c.url === "/api/secrets/anthropic_api_key");
      expect(save?.body).toEqual({ value: "sk-ant-api03-test", scope: "everywhere" });
    });
  });

  it("moves a feature with its own key back onto the main key", async () => {
    renderPage();
    await screen.findByTestId("apikeys-voice");
    openAgents();
    fireEvent.click(await screen.findByRole("button", { name: "Google Gemini" }));
    const row = await screen.findByTestId("provider-separate-key-realtime_gemini_api_key");
    fireEvent.click(within(row).getByRole("button"));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "DELETE" && c.url === "/api/secrets/realtime_gemini_api_key")).toBe(true),
    );
  });

  it("hides a model from the agents with its switch", async () => {
    renderPage();
    await screen.findByTestId("apikeys-voice");
    openAgents();
    fireEvent.click(await screen.findByRole("button", { name: "Anthropic" }));
    const models = await screen.findByTestId("agent-models-claude-api");
    await waitFor(() =>
      expect((within(models).getByRole("switch", { name: "Sonnet" }) as HTMLButtonElement).disabled).toBe(false),
    );
    fireEvent.click(within(models).getByRole("switch", { name: "Sonnet" }));
    await waitFor(() => {
      const put = calls.find((c) => c.method === "PUT" && c.url === "/api/society/provider-prefs");
      expect(put?.body).toEqual({ hidden_models: { "claude-api": ["sonnet"] } });
    });
  });

  it("shows the sign-in with the account and the binary behind it", async () => {
    renderPage();
    await screen.findByTestId("apikeys-voice");
    openAgents();
    fireEvent.click(await screen.findByRole("button", { name: "Anthropic" }));
    const detail = await screen.findByTestId("agent-provider-detail-claude-api");
    await waitFor(() => expect(detail.textContent).toContain("me@example.com"));
    expect(within(detail).getByTestId("subscription-disconnect")).toBeTruthy();
    expect((within(detail).getByLabelText("Binary path") as HTMLInputElement).value).toBe("/usr/bin/claude");
  });

  it("opens the failing agent provider and shows its trouble banner when linked from a notice", async () => {
    routeOverrides.families = {
      families: [
        ...FAMILIES,
        {
          id: "openai", label: "OpenAI", logo_id: "openai", local: false,
          key_slot: "openai_api_key", key_present: true, separate_keys: [],
          dashboard_url: null, signup_url: null, subscription: null,
          provider_ids: ["openai", "codex"], hidden_ids: ["openai-live-subscription"],
          agent_ids: ["openai", "openai-codex"],
        },
      ],
    };
    useStatusLightStore.setState({
      light: {
        counts: { running: 0, needs_you: 0 }, running: [], needs_you: [], findings: [], tone: "warn",
        trouble: [{ provider: "openai-codex", account: "", class: "quota", reason: "usage limit reached; usable again around Thu 09:18", blocked: false }],
      },
      error: false,
    });
    requestApiKeysTab("agents", null, "openai-codex");
    renderPage();
    const detail = await screen.findByTestId("agent-provider-detail-openai");
    const banner = within(detail).getByTestId("provider-trouble-banner");
    expect(banner.textContent).toContain("usage limit reached; usable again around Thu 09:18");

    // Switching target while already mounted moves selection immediately.
    act(() => requestApiKeysTab("agents", null, "claude-cli"));
    await screen.findByTestId("agent-provider-detail-claude-api");
  });

  it("opens the failing realtime provider and shows its trouble banner on the Live calls tab", async () => {
    localStorage.setItem("jarvis.apikeys.tab", "agents");
    useStatusLightStore.setState({
      light: {
        counts: { running: 0, needs_you: 0 }, running: [], needs_you: [], findings: [], tone: "warn",
        trouble: [{ provider: "openai-live-subscription", account: "work", class: "model_unavailable", reason: "model not available", blocked: true }],
      },
      error: false,
    });
    requestApiKeysTab("voice", null, "openai-live-subscription");
    renderPage();
    const voice = await screen.findByTestId("apikeys-voice");
    expect(await within(voice).findByTestId("live-profile")).toBeTruthy();
    const banner = within(voice).getByTestId("voice-provider-trouble-banner");
    expect(banner.textContent).toContain("model not available");
  });
});
