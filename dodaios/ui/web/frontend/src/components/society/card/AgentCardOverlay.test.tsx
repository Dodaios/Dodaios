/**
 * The workspace wires the frame together: roster and chat in one
 * grid, a model save in the details pane held against the composer's Send,
 * and the keyboard shortcuts live only while the section is on screen.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import type { SocietyAgent } from "../data";

const renders = { chat: 0 };

let useHeaderModelSlot: typeof import("./headerModelSlot").useHeaderModelSlot;
let AgentCardOverlay: typeof import("./AgentCardOverlay").AgentCardOverlay;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/i18n", () => ({ useT: () => (key: string) => key, useLocaleChunk: () => true, useUiLanguage: () => "en" }));
  vi.doMock("./OptionsRail", () => ({
    OptionsRail: ({ agent, onModelSavingChange }: { agent: SocietyAgent; onModelSavingChange?: (saving: boolean) => void }) => (
      <aside aria-label="Details">{agent.name}<button type="button" onClick={() => onModelSavingChange?.(true)}>save model</button></aside>
    ),
  }));
  vi.doMock("../chat/AgentModelPicker", () => ({ AgentModelPicker: () => <button type="button">brain</button> }));
  ({ useHeaderModelSlot } = await import("./headerModelSlot"));
  vi.doMock("../chat/AgentChatPanel", async () => {
    const { create } = await import("zustand");
    const store = create(() => ({ busy: false, activeSessionId: null, sessions: [], loadSessions: async () => undefined }));
    function ChatProbe({ agent }: { agent: SocietyAgent }) {
      renders.chat += 1;
      const slot = useHeaderModelSlot();
      return <div data-testid="chat-probe" data-saving={slot?.saving ? "yes" : "no"}>{agent.name}</div>;
    }
    return { AgentChatPanel: ChatProbe, useSocietyChatStore: store };
  });
  ({ AgentCardOverlay } = await import("./AgentCardOverlay"));
});

afterAll(() => {
  vi.doUnmock("@/i18n");
  vi.doUnmock("./OptionsRail");
  vi.doUnmock("../chat/AgentModelPicker");
  vi.doUnmock("../chat/AgentChatPanel");
  vi.resetModules();
});

function agent(over: Partial<SocietyAgent> & Pick<SocietyAgent, "agentId" | "name">): SocietyAgent {
  return {
    title: "Title", description: "", tier: "specialist", provider: "", providerLabel: "", model: "", effort: "",
    figure: null, palette: { primary: "#000", secondary: "#111", accent: "#222" }, grantMode: "all", toolGrants: [],
    focus: [], denies: [], approvalRules: { requireApproval: [], alwaysAllow: [] }, permissionCeiling: "ask",
    dailyBudgetUsd: 0, checkpoint: "idle", state: "idle", lifecycle: "active", createdMs: 0, maxConcurrentRuns: 1,
    workspaceDir: "", wikiNamespace: "", chatSessionId: null, routines: [],
    stats: { runs: 0, totalCostUsd: 0, spentTodayUsd: 0, lastActiveMs: null },
    ...over,
  };
}

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
});

function mount(props: Partial<Parameters<typeof AgentCardOverlay>[0]> = {}) {
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ providers: [] }) })));
  const roster = [agent({ agentId: "lead", name: "Lead", tier: "lead" }), agent({ agentId: "a", name: "Alpha" }), agent({ agentId: "b", name: "Beta" })];
  const onSelectAgent = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}>
    <AgentCardOverlay embedded agent={roster[1]} roster={roster} onSelectAgent={onSelectAgent} onClose={() => undefined} {...props} />
  </QueryClientProvider>);
  return { onSelectAgent };
}

describe("AgentCardOverlay", () => {
  it("renders roster, chat and details once, without a render storm", () => {
    renders.chat = 0;
    mount();
    expect(screen.getByTestId("society-roster-rail")).toBeTruthy();
    // No name pill over the chat: the chat reaches the top of its column.
    expect(screen.queryByTestId("agent-header")).toBeNull();
    // The details pane is mounted but closed: the section opens on a plain chat.
    expect(screen.getByRole("complementary", { name: "Details", hidden: true }).textContent).toContain("Alpha");
    expect(screen.getByTestId("shell-details").hidden).toBe(true);
    expect(renders.chat).toBeLessThan(5);
  });

  it("keeps the header free of pickers and holds Send while the details pane saves a model", () => {
    mount();
    expect(screen.queryByRole("button", { name: "brain" })).toBeNull();
    expect(screen.getByTestId("chat-probe").dataset.saving).toBe("no");
    fireEvent.click(screen.getByRole("button", { name: "save model", hidden: true }));
    expect(screen.getByTestId("chat-probe").dataset.saving).toBe("yes");
  });

  it("opens and closes the details pane from the open agent's roster row", () => {
    const { onSelectAgent } = mount();
    const row = document.querySelector<HTMLButtonElement>('[data-testid="society-roster-rail"] [aria-current="true"]');
    expect(row).toBeTruthy();
    fireEvent.click(row!);
    expect(screen.getByTestId("shell-details").hidden).toBe(false);
    fireEvent.click(row!);
    expect(screen.getByTestId("shell-details").hidden).toBe(true);
    expect(onSelectAgent).not.toHaveBeenCalled();
  });

  it("steps to the next agent with Alt + Arrow Down only while active", () => {
    const { onSelectAgent } = mount();
    fireEvent.keyDown(window, { key: "ArrowDown", altKey: true });
    expect(onSelectAgent).toHaveBeenCalledWith("b");
    cleanup();
    const inactive = mount({ active: false });
    fireEvent.keyDown(window, { key: "ArrowDown", altKey: true });
    expect(inactive.onSelectAgent).not.toHaveBeenCalled();
  });
});
