import { cleanup, render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { LiveProfile, type LiveAuthMode, type LiveProfileValue } from "./LiveProfile";

vi.mock("@/i18n", () => ({ useT: () => (key: string) => key }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("requires an explicit thinking model and sends one coherent selection", async () => {
  const requests: { path: string; body: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string, init?: RequestInit) => {
      if (init?.method === "PUT") {
        requests.push({ path, body: JSON.parse(String(init.body)) });
        return { ok: true, json: async () => ({}) };
      }
      return {
        ok: true,
        json: async () =>
          path.endsWith("options")
            ? {
                models: [{ id: "chosen-model", label: "Chosen" }],
                voices: ["gleam"],
                efforts: ["medium"],
              }
            : {
                key_ready: true,
                agent_configured: true,
                profile: {
                  model: "gpt-live-1",
                  voice: "gleam",
                  backend_model: "",
                  reasoning_effort: "medium",
                  web_search: true,
                  instructions: "",
                  backend_instructions: "",
                  configured: false,
                },
              },
      };
    }),
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  client.setQueryData(["unrelated-background-work"], { ready: true });
  const onSaved = vi.fn();
  render(
    <QueryClientProvider client={client}>
      <LiveProfile onSaved={onSaved} />
    </QueryClientProvider>,
  );
  const button = await screen.findByRole("button", { name: "live.save" });
  expect((button as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole("combobox", { name: "live.thinking_model" }));
  fireEvent.click(await screen.findByRole("option", { name: /Chosen/ }));
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(requests[0]).toMatchObject({
    path: "/api/live/profile",
    body: {
      model: "gpt-live-1",
      backend_model: "chosen-model",
      configured: true,
      reasoning_effort: "medium",
      web_search: true,
    },
  });
  await waitFor(() => expect(onSaved).toHaveBeenCalledOnce());
  expect(client.getQueryState(["unrelated-background-work"])?.isInvalidated).toBe(false);
  client.clear();
});

it("recognizes a newly connected key and auto-saves the user's model choice", async () => {
  let keyReady = false;
  const writes: unknown[] = [];
  const fetcher = vi.fn(async (path: string, init?: RequestInit) => {
    if (init?.method === "PUT") {
      writes.push(JSON.parse(String(init.body)));
      return { ok: true, json: async () => ({}) };
    }
    return {
      ok: true,
      json: async () => path.endsWith("options") ? {
        models: [{ id: "chosen-model", label: "Chosen" }], voices: ["gleam"], efforts: ["medium"],
      } : {
        key_ready: keyReady, active: false, agent_configured: true,
        profile: { model: "gpt-live-1", voice: "gleam", backend_model: "", reasoning_effort: "medium", web_search: true, instructions: "", backend_instructions: "", configured: false },
      },
    };
  });
  vi.stubGlobal("fetch", fetcher);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><LiveProfile /></QueryClientProvider>);
  await screen.findByRole("combobox", { name: "live.thinking_model" });
  fireEvent.click(screen.getByRole("combobox", { name: "live.thinking_model" }));
  fireEvent.click(await screen.findByRole("option", { name: /Chosen/ }));
  expect(writes).toHaveLength(0);
  keyReady = true;
  fireEvent(window, new CustomEvent("jarvis:secret-configured"));
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0]).toMatchObject({ backend_model: "chosen-model", configured: true });
  client.clear();
});

it("applies a new thinking model at once when Live is already set up", async () => {
  const requests: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string, init?: RequestInit) => {
      if (init?.method === "PUT") {
        requests.push(JSON.parse(String(init.body)));
        return { ok: true, json: async () => ({}) };
      }
      return {
        ok: true,
        json: async () => path.endsWith("options") ? {
          models: [{ id: "old-model", label: "Old" }, { id: "cheap-model", label: "Cheap" }],
          voices: ["gleam"], efforts: ["medium"],
        } : {
          key_ready: true, active: true, agent_configured: true,
          profile: { model: "gpt-live-1", voice: "gleam", backend_model: "old-model", reasoning_effort: "medium", web_search: true, instructions: "", backend_instructions: "", configured: true },
        },
      };
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><LiveProfile /></QueryClientProvider>);
  fireEvent.click(await screen.findByRole("combobox", { name: "live.thinking_model" }));
  fireEvent.click(await screen.findByRole("option", { name: /Cheap/ }));
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(requests[0]).toMatchObject({ backend_model: "cheap-model", configured: true });
  client.clear();
});

function subscriptionSetup({ initialModel = "", fast = false, accountMode = "subscription", catalogFails = false, modelEfforts, selectedAuthMode }: {
  initialModel?: string; fast?: boolean; accountMode?: string; catalogFails?: boolean; modelEfforts?: string[]; selectedAuthMode?: LiveAuthMode;
} = {}) {
  let saved: LiveProfileValue = {
    auth_mode: "api_key", model: "gpt-live-1", voice: "gleam", backend_model: "api-model",
    reasoning_effort: "high", subscription_voice: "cove", subscription_backend_model: initialModel,
    subscription_reasoning_effort: "medium", subscription_account_id: "",
    web_search: true, instructions: "", backend_instructions: "", configured: true,
  };
  const writes: LiveProfileValue[] = [];
  const fetcher = vi.fn(async (path: string, init?: RequestInit) => {
    if (init?.method === "PUT") {
      saved = JSON.parse(String(init.body)) as LiveProfileValue;
      writes.push(saved);
      return { ok: true, json: async () => ({ profile: saved }) };
    }
    if (path === "/api/agent-accounts") return { ok: true, json: async () => ({ platforms: [{
      platform: "codex", active_account: "codex:default", accounts: [{
        id: "codex:default", label: "My ChatGPT", connected: true, mode: accountMode,
      }],
    }] }) };
    if (path.includes("auth_mode=chatgpt_subscription")) return {
      ok: !catalogFails, status: catalogFails ? 503 : 200,
      json: async () => ({ models: [{ id: "subscription-model", label: "Subscription model", fast_available: fast, efforts: modelEfforts }], voices: ["cove"], efforts: ["medium"] }),
    };
    if (path.endsWith("options")) return { ok: true, json: async () => ({
      models: [{ id: "api-model", label: "API model" }], voices: ["gleam"], efforts: ["high"],
    }) };
    return { ok: true, json: async () => ({
      profile: saved, active: true, key_ready: false, agent_configured: false,
      subscription: { account_id: "codex:default", account_connected: true, voice_status: "unverified" },
    }) };
  });
  vi.stubGlobal("fetch", fetcher);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onAuthModeChange = vi.fn();
  render(<QueryClientProvider client={client}><LiveProfile onAuthModeChange={onAuthModeChange} selectedAuthMode={selectedAuthMode} /></QueryClientProvider>);
  return { client, fetcher, writes, onAuthModeChange };
}

async function selectSubscription() {
  fireEvent.click(await screen.findByRole("radio", { name: "providers_page.access_subscription" }));
}

it("keeps hosted web search editable only for API mode and preserves its setting", async () => {
  const { client, writes } = subscriptionSetup();
  const search = await screen.findByRole("switch", { name: "live.web_search" });
  expect(search.getAttribute("aria-checked")).toBe("true");
  fireEvent.click(search);
  expect(search.getAttribute("aria-checked")).toBe("false");
  await selectSubscription();
  await screen.findByText("live.subscription_connected");
  expect(screen.queryByRole("switch", { name: "live.web_search" })).toBeNull();
  await waitFor(() => expect((screen.getByRole("combobox", { name: "live.thinking_model" }) as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByRole("combobox", { name: "live.thinking_model" }));
  fireEvent.click(await screen.findByRole("option", { name: /Subscription model/ }));
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0].web_search).toBe(false);
  fireEvent.click(screen.getByRole("radio", { name: "providers_page.access_api_key" }));
  expect(screen.getByRole("switch", { name: "live.web_search" }).getAttribute("aria-checked")).toBe("false");
  client.clear();
});

it("opens a dedicated subscription row in its own mode without rewriting the stored API profile", async () => {
  const { client, writes, onAuthModeChange } = subscriptionSetup({ selectedAuthMode: "chatgpt_subscription" });
  await screen.findByText("live.subscription_connected");
  expect(screen.queryByRole("radiogroup", { name: "live.billing_method" })).toBeNull();
  expect(screen.getByText("providers_page.access_subscription")).toBeTruthy();
  await waitFor(() => expect(screen.getByRole("combobox", { name: "live.voice" }).textContent).toContain("Cove"));
  expect(onAuthModeChange).toHaveBeenLastCalledWith("chatgpt_subscription", true);
  expect(writes).toHaveLength(0);
  expect((screen.getByRole("button", { name: "live.save" }) as HTMLButtonElement).disabled).toBe(true);
  client.clear();
});

it("saves subscription voice without an API key and preserves the complete API selection", async () => {
  const { client, writes, fetcher, onAuthModeChange } = subscriptionSetup();
  await selectSubscription();
  await screen.findByText("live.subscription_connected");
  expect(screen.queryByText("live.subscription_voice_unverified")).toBeNull();
  expect(screen.queryByText("live.key_required")).toBeNull();
  expect(screen.queryByRole("button", { name: "live.use_for_agents" })).toBeNull();
  await waitFor(() => expect((screen.getByRole("combobox", { name: "live.thinking_model" }) as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByRole("combobox", { name: "live.thinking_model" }));
  expect(screen.queryByRole("option", { name: /API model/ })).toBeNull();
  fireEvent.click(await screen.findByRole("option", { name: /Subscription model/ }));
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(screen.getByText("live.fast_unavailable")).toBeTruthy();
  expect((screen.getByRole("radio", { name: "live.speed_fast" }) as HTMLButtonElement).disabled).toBe(true);
  expect(writes[0]).toMatchObject({
    auth_mode: "chatgpt_subscription", subscription_backend_model: "subscription-model",
    subscription_voice: "cove", subscription_reasoning_effort: "medium",
    model: "gpt-live-1", voice: "gleam", backend_model: "api-model", reasoning_effort: "high",
  });
  expect(fetcher.mock.calls.some(([path]) => path === "/api/live/options?auth_mode=chatgpt_subscription&account_id=codex%3Adefault")).toBe(true);
  await screen.findByText("live.saved");
  expect(onAuthModeChange).toHaveBeenLastCalledWith("chatgpt_subscription", false);
  fireEvent.click(screen.getByRole("radio", { name: "providers_page.access_api_key" }));
  expect(screen.getByRole("combobox", { name: "live.voice" }).textContent).toContain("Gleam");
  expect(screen.getByRole("combobox", { name: "live.thinking_model" }).textContent).toContain("API model");
  expect(writes).toHaveLength(1);
  client.clear();
});

it("does not offer Fast for an unavailable automatic pairing", async () => {
  const { client, writes } = subscriptionSetup({
    selectedAuthMode: "chatgpt_subscription", initialModel: "auto:unlisted+subscription-model", fast: true,
  });
  await screen.findByText("live.subscription_connected");
  await waitFor(() => expect((screen.getByRole("combobox", { name: "live.thinking_model" }) as HTMLButtonElement).disabled).toBe(false));
  expect((screen.getByRole("radio", { name: "live.speed_fast" }) as HTMLButtonElement).disabled).toBe(true);
  expect(writes).toHaveLength(0);
  client.clear();
});

it("saves Fast and Standard independently of model, effort and API access", async () => {
  const { client, writes } = subscriptionSetup({ fast: true });
  await selectSubscription();
  await screen.findByText("live.subscription_connected");
  await waitFor(() => expect((screen.getByRole("combobox", { name: "live.thinking_model" }) as HTMLButtonElement).disabled).toBe(false));
  const radio = (name: string) => screen.getByRole("radio", { name });
  expect(radio("live.speed_standard").getAttribute("aria-checked")).toBe("true");
  expect((radio("live.speed_fast") as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole("combobox", { name: "live.thinking_model" }));
  fireEvent.click(await screen.findByRole("option", { name: /Subscription model/ }));
  await screen.findByText("live.saved");
  fireEvent.click(radio("live.speed_fast"));
  await screen.findByText("live.fast_unconfirmed");
  await waitFor(() => expect(writes[1]).toMatchObject({
    auth_mode: "chatgpt_subscription", subscription_speed: "fast",
    subscription_backend_model: "subscription-model", subscription_reasoning_effort: "medium",
  }));
  await screen.findByText("live.saved");
  client.setQueryData(["live-profile"], {
    active: true, profile: writes[1],
    subscription: { account_id: "codex:default", account_connected: true, fast_status: "not_applied" },
  });
  await screen.findByText("live.fast_not_applied");
  fireEvent.click(radio("live.speed_standard"));
  await waitFor(() => expect(writes[2]?.subscription_speed).toBe("standard"));
  client.clear();
});

it("does not treat a Codex API-key login as a ChatGPT subscription", async () => {
  const { client, writes, fetcher } = subscriptionSetup({ accountMode: "api_key" });
  await selectSubscription();
  await screen.findByRole("button", { name: "live.subscription_sign_in" });
  expect(screen.queryByText("live.subscription_connected")).toBeNull();
  expect(fetcher.mock.calls.some(([path]) => path.includes("auth_mode=chatgpt_subscription"))).toBe(false);
  expect(writes).toHaveLength(0);
  client.clear();
});

it("offers only the selected subscription model's advertised reasoning levels", async () => {
  const { client, writes } = subscriptionSetup({ modelEfforts: ["low", "high", "max"] });
  await selectSubscription();
  await waitFor(() => expect((screen.getByRole("combobox", { name: "live.thinking_model" }) as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByRole("combobox", { name: "live.thinking_model" }));
  fireEvent.click(await screen.findByRole("option", { name: /Subscription model/ }));
  await waitFor(() => expect(writes).toHaveLength(1));
  await waitFor(() => expect((screen.getByRole("combobox", { name: "live.reasoning" }) as HTMLButtonElement).disabled).toBe(false));
  expect(screen.getByRole("combobox", { name: "live.reasoning" }).textContent).toContain("live.model_default");
  fireEvent.click(screen.getByRole("combobox", { name: "live.reasoning" }));
  expect(screen.queryByRole("option", { name: "Medium" })).toBeNull();
  expect(screen.getByRole("option", { name: "Low" })).toBeTruthy();
  fireEvent.click(screen.getByRole("option", { name: "Max" }));
  await waitFor(() => expect(writes).toHaveLength(2));
  expect(writes[1]).toMatchObject({ subscription_reasoning_effort: "max", reasoning_effort: "high" });
  await screen.findByText("live.saved");
  client.clear();
});

it("keeps subscription selection when its catalog fails instead of using API options", async () => {
  const { client, writes } = subscriptionSetup({ catalogFails: true });
  await selectSubscription();
  await screen.findByText("live.options_failed");
  expect((screen.getByRole("combobox", { name: "live.thinking_model" }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByRole("radio", { name: "providers_page.access_subscription" }).getAttribute("aria-checked")).toBe("true");
  expect(writes).toHaveLength(0);
  client.clear();
});

it("auto-activates GPT-Live when selected via the realtime model picker", async () => {
  const writes: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string, init?: RequestInit) => {
      if (init?.method === "PUT") {
        writes.push(JSON.parse(String(init.body)));
        return { ok: true, json: async () => ({}) };
      }
      return {
        ok: true,
        json: async () => path.endsWith("options") ? {
          models: [{ id: "chosen-model", label: "Chosen" }],
          voices: ["gleam"], efforts: ["medium"],
        } : {
          key_ready: true, active: false, agent_configured: true,
          profile: { model: "gpt-live-1", voice: "gleam", backend_model: "chosen-model", reasoning_effort: "medium", web_search: true, instructions: "", backend_instructions: "", configured: true },
        },
      };
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><LiveProfile autoActivate /></QueryClientProvider>);
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0]).toMatchObject({ backend_model: "chosen-model", configured: true });
  client.clear();
});

it("refreshes subscription accounts and profile when jarvis:subscription-changed fires", async () => {
  let connected = false;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) => {
      if (path === "/api/agent-accounts") {
        return {
          ok: true,
          json: async () => ({
            platforms: [{
              platform: "codex",
              active_account: "codex:default",
              accounts: [{ id: "codex:default", label: "ChatGPT", connected, mode: connected ? "subscription" : "unknown" }],
            }],
          }),
        };
      }
      if (path.includes("auth_mode=chatgpt_subscription")) {
        return {
          ok: true,
          json: async () => ({ models: [{ id: "sub-model", label: "Sub Model" }], voices: ["cove"], efforts: ["medium"] }),
        };
      }
      return {
        ok: true,
        json: async () => ({
          key_ready: false,
          active: false,
          agent_configured: true,
          subscription: { account_id: "codex:default", account_connected: connected, voice_status: "unverified" },
          profile: {
            auth_mode: "chatgpt_subscription",
            model: "gpt-live-1",
            voice: "gleam",
            backend_model: "",
            reasoning_effort: "medium",
            subscription_account_id: "codex:default",
            subscription_voice: "cove",
            subscription_backend_model: "sub-model",
            subscription_reasoning_effort: "medium",
            web_search: true,
            instructions: "",
            backend_instructions: "",
            configured: true,
          },
        }),
      };
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><LiveProfile /></QueryClientProvider>);
  await waitFor(() =>
    expect(screen.getByTestId("live-profile-status").textContent).toContain("live.subscription_sign_in"),
  );
  connected = true;
  fireEvent(window, new CustomEvent("jarvis:subscription-changed", { detail: { kind: "codex" } }));
  await waitFor(() =>
    expect((screen.getByRole("button", { name: "live.save" }) as HTMLButtonElement).disabled).toBe(false),
  );
  client.clear();
});


it("suggests the account's Sol only until an explicit choice is saved", async () => {
  let saved = {
    auth_mode: "api_key", model: "gpt-live-1.1", backend_model: "", reasoning_effort: "medium",
    voice: "gleam", web_search: true, instructions: "", backend_instructions: "", configured: false,
  };
  const writes: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    if (init?.method === "PUT") {
      saved = JSON.parse(String(init.body));
      writes.push(saved);
    }
    return { ok: true, json: async () => path.endsWith("options") ? {
      models: [{ id: "gpt-6.2-sol", label: "Sol" }, { id: "gpt-6-luna", label: "Luna" }],
      default_model: "gpt-6.2-sol", voices: ["gleam"], efforts: ["medium"],
      voice_models: ["gpt-live-1.1"],
    } : { key_ready: true, active: saved.configured, agent_configured: true, profile: saved } };
  }));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><LiveProfile /></QueryClientProvider>);
  const picker = () => screen.getByRole("combobox", { name: "live.thinking_model" });
  await waitFor(() => expect(picker().textContent).toContain("Sol"));
  expect(writes).toEqual([]);
  expect(screen.getByRole("combobox", { name: "live.voice_model" }).textContent).toContain("gpt-live-1.1");
  fireEvent.click(picker());
  fireEvent.click(await screen.findByRole("option", { name: /Luna/ }));
  await screen.findByText("live.saved");
  fireEvent(window, new CustomEvent("jarvis:secret-configured"));
  await waitFor(() => expect(picker().textContent).toContain("Luna"));
  expect(writes).toHaveLength(1);
  expect(saved.backend_model).toBe("gpt-6-luna");
  client.clear();
});


it("shows the existing restart action when the desktop still serves the old Live contract", async () => {
  const { client, writes } = subscriptionSetup({ selectedAuthMode: "chatgpt_subscription" });
  await screen.findByText("providers_page.restart_title");
  expect(screen.getByRole("button", { name: "taskbar_view.restart_now" })).toBeTruthy();
  expect(writes).toEqual([]);
  client.clear();
});
