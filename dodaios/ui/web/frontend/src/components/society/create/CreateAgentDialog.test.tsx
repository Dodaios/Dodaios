import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { ProviderOption } from "@/store/agentChat";
import { CreateAgentDialogHost } from "./CreateAgentDialog";
import { isCreateCancelled, useCreateAgentDialog } from "./createAgentStore";
import { MODEL_ACCESS_KEY } from "@/lib/modelAccess";

vi.mock("@/i18n", () => ({ useT: () => (key: string) => key }));
vi.mock("../companion/CompanionEditor", () => ({
  CompanionEditor: ({ value }: { value: { shape: string } }) => <div data-testid="companion-editor">{value.shape}</div>,
}));
const { createAgent, ways, menu } = vi.hoisted(() => ({
  createAgent: vi.fn(),
  ways: { value: {} as unknown },
  menu: { options: [] as unknown[], live: {} as Record<string, unknown[]> },
}));
vi.mock("../data", async () => {
  class AgentNameTaken extends Error {}
  return { AgentNameTaken, useCreateSocietyAgent: () => createAgent };
});
vi.mock("../chat/useModelMenuData", () => ({
  useModelMenuData: () => ({
    options: menu.options, providers: [], live: menu.live,
    loading: false, refreshing: false, failed: false, refresh: () => Promise.resolve(),
  }),
}));
vi.mock("@/lib/modelAccessWays", async () => {
  const { useQuery } = await import("@tanstack/react-query");
  return { useAccessWays: () => useQuery({ queryKey: ["ways"], queryFn: () => ways.value }) };
});

function provider(over: Partial<ProviderOption>): ProviderOption {
  return {
    id: "openai", label: "OpenAI", family: "openai", runner: "brain", models_source: "live",
    curated_models: [{ id: "gpt-5.2", label: "GPT-5.2" }, { id: "gpt-5.5", label: "GPT-5.5" }],
    default_model: "", keyless: false, native_resume: false, effort_levels: [], default_effort: "",
    permission_modes: [], default_permission_mode: "", cli_installed: null, connected: true, active: false,
    ...over,
  };
}

const OPENAI = provider({});
const OLLAMA = provider({ id: "ollama", label: "Ollama", family: "ollama", keyless: true, curated_models: [] });
const CLAUDE = provider({
  id: "claude-api", label: "Anthropic Claude", family: "claude", runner: "claude-cli", models_source: "curated",
  cli_installed: true, curated_models: [{ id: "opusplan", label: "Opus Plan" }, { id: "claude-opus-5", label: "Claude Opus 5" }],
});

function mount() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <CreateAgentDialogHost />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  localStorage.removeItem(MODEL_ACCESS_KEY);
  ways.value = {};
  menu.options = [OPENAI, OLLAMA];
  menu.live = { ollama: [{ id: "qwen3:8b", label: "qwen3:8b" }] };
});
afterEach(async () => {
  cleanup();
  vi.clearAllMocks();
  // Settle anything a test left open, so the next test's request starts clean.
  act(() => useCreateAgentDialog.getState().cancel());
  // A closed dialog hands focus back in a timer; let it run while the page still exists.
  await new Promise((resolve) => setTimeout(resolve, 0));
});

describe("CreateAgentDialog", () => {
  test("a remembered access billed per use never beats the plan; a pick here is saved", async () => {
    localStorage.setItem(MODEL_ACCESS_KEY, JSON.stringify({ claude: "api" }));
    ways.value = { "claude-api": ["api", "subscription"] };
    menu.options = [CLAUDE];
    mount();
    act(() => { useCreateAgentDialog.getState().request().catch(() => undefined); });
    const plan = await screen.findByRole("radio", { name: "society.create.kind_subscription" });
    await waitFor(() => expect(plan.getAttribute("aria-checked")).toBe("true"));
    fireEvent.click(screen.getByRole("radio", { name: "society.create.kind_api" }));
    expect(JSON.parse(localStorage.getItem(MODEL_ACCESS_KEY)!)).toEqual({ claude: "api" });
    await waitFor(() => expect(screen.getByRole("radio", { name: "society.create.kind_api" }).getAttribute("aria-checked")).toBe("true"));
  });

  test("uses a remembered access that is not billed per use", async () => {
    localStorage.setItem(MODEL_ACCESS_KEY, JSON.stringify({ claude: "subscription" }));
    ways.value = { "claude-api": ["api", "subscription"] };
    menu.options = [CLAUDE];
    mount();
    act(() => { useCreateAgentDialog.getState().request().catch(() => undefined); });
    const plan = await screen.findByRole("radio", { name: "society.create.kind_subscription" });
    await waitFor(() => expect(plan.getAttribute("aria-checked")).toBe("true"));
  });
  test("creates a named agent with a provider and a companion", async () => {
    const agent = { agentId: "agent-1", name: "Scout" };
    createAgent.mockResolvedValue(agent);
    mount();
    let pending!: Promise<unknown>;
    act(() => { pending = useCreateAgentDialog.getState().request(); });
    fireEvent.change(await screen.findByTestId("create-agent-name"), { target: { value: "Scout" } });
    await screen.findByTestId("create-agent-provider");
    fireEvent.click(screen.getByTestId("create-agent-submit"));
    await expect(pending).resolves.toBe(agent);
    const choice = createAgent.mock.calls[0][0];
    // A local model beats a per-use API key as the first pick.
    expect(choice).toMatchObject({ name: "Scout", provider: "ollama", model: "qwen3:8b", accountId: "" });
    expect(choice.companion.shape).toBeTruthy();
    expect(useCreateAgentDialog.getState().open).toBe(false);
  });

  test("an agent picks a provider, its access and a model too", async () => {
    createAgent.mockResolvedValue({ agentId: "agent-2" });
    mount();
    act(() => { useCreateAgentDialog.getState().request().catch(() => undefined); });
    await screen.findByTestId("create-agent-provider");
    expect(screen.getByTestId("create-agent-model")).toBeTruthy();
    expect(screen.getByRole("radio", { name: "society.create.kind_local" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.queryByTestId("create-agent-access-cost")).toBeNull();
    // Creation waits until the backend said which ways of paying work.
    await waitFor(() => expect((screen.getByTestId("create-agent-submit") as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByTestId("create-agent-submit"));
    await waitFor(() => expect(createAgent).toHaveBeenCalled());
    expect(createAgent.mock.calls[0][0]).toMatchObject({ provider: "ollama", model: "qwen3:8b" });
  });

  test("Claude can run on the subscription or on the API key", async () => {
    ways.value = { "claude-api": ["api", "subscription"] };
    menu.options = [CLAUDE, OPENAI];
    createAgent.mockResolvedValue({ agentId: "agent-4" });
    mount();
    act(() => { useCreateAgentDialog.getState().request().catch(() => undefined); });
    const subscription = await screen.findByRole("radio", { name: "society.create.kind_subscription" });
    await waitFor(() => expect(subscription.getAttribute("aria-checked")).toBe("true"));
    fireEvent.click(screen.getByRole("radio", { name: "society.create.kind_api" }));
    fireEvent.click(screen.getByTestId("create-agent-submit"));
    await waitFor(() => expect(createAgent).toHaveBeenCalled());
    expect(createAgent.mock.calls[0][0]).toMatchObject({
      provider: "claude-api", model: "claude-opus-5", accountId: "api-key",
    });
  });

  test("arrow keys move the access choice and only one radio is a tab stop", async () => {
    ways.value = { "claude-api": ["api", "subscription"] };
    menu.options = [CLAUDE, OPENAI];
    mount();
    act(() => { useCreateAgentDialog.getState().request().catch(() => undefined); });
    const subscription = await screen.findByRole("radio", { name: "society.create.kind_subscription" });
    await waitFor(() => expect(subscription.getAttribute("aria-checked")).toBe("true"));
    const api = await screen.findByRole("radio", { name: "society.create.kind_api" });
    await waitFor(() => expect(subscription.getAttribute("aria-checked")).toBe("true"));
    expect([subscription.tabIndex, api.tabIndex]).toEqual([0, -1]);
    fireEvent.keyDown(subscription, { key: "ArrowRight" });
    await waitFor(() => expect(api.getAttribute("aria-checked")).toBe("true"));
    expect(document.activeElement).toBe(api);
    expect([subscription.tabIndex, api.tabIndex]).toEqual([-1, 0]);
    expect(screen.getByTestId("create-agent-access").getAttribute("aria-describedby")).toBeTruthy();
  });

  test("creation waits while the ways of paying are still read, so no seat billed per use slips through", async () => {
    ways.value = new Promise(() => undefined);
    menu.options = [CLAUDE, OPENAI];
    mount();
    act(() => { useCreateAgentDialog.getState().request().catch(() => undefined); });
    await screen.findByTestId("create-agent-provider");
    expect((screen.getByTestId("create-agent-submit") as HTMLButtonElement).disabled).toBe(true);
  });

  test("an agent with nothing connected still starts on the chat's seat", async () => {
    menu.options = [];
    createAgent.mockResolvedValue({ agentId: "agent-5" });
    mount();
    act(() => { useCreateAgentDialog.getState().request().catch(() => undefined); });
    await screen.findByText("society.create_agent.no_provider_jarvis");
    await waitFor(() => expect((screen.getByTestId("create-agent-submit") as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByTestId("create-agent-submit"));
    await waitFor(() => expect(createAgent).toHaveBeenCalled());
    expect(createAgent.mock.calls[0][0]).toMatchObject({ provider: undefined });
    expect(screen.queryByTestId("create-agent-provider")).toBeNull();
  });

  test("closing the dialog cancels the request quietly", async () => {
    mount();
    let pending!: Promise<unknown>;
    // Catch at once: the rejection must never be unhandled, even for a tick.
    act(() => { pending = useCreateAgentDialog.getState().request().catch((exc: unknown) => exc); });
    fireEvent.click(await screen.findByRole("button", { name: "society.create_agent.cancel" }));
    const error = await pending;
    expect(isCreateCancelled(error)).toBe(true);
    expect(createAgent).not.toHaveBeenCalled();
  });
});
