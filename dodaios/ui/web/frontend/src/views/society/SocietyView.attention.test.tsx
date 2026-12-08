import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";

let useEventStore: typeof import("@/store/events").useEventStore;
let useAgentNavigation: typeof import("./agentNavigation").useAgentNavigation;
let LAST_AGENT_STORAGE_KEY: typeof import("./lastAgent").LAST_AGENT_STORAGE_KEY;
let SocietyView: typeof import("./SocietyView").SocietyView;

const reveal = { calls: [] as unknown[] };

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("./agentNavigation", async (importOriginal) => {
    const actual = await importOriginal<typeof import("./agentNavigation")>();
    return { ...actual, revealCard: vi.fn(async (target: unknown) => { reveal.calls.push(target); return true; }) };
  });
  vi.doMock("@/hooks/useAppInstance", () => ({ useAppInstance: () => ({ name: "default", isDev: false }) }));
  vi.doMock("@tanstack/react-query", async (importOriginal) => ({
    ...(await importOriginal<typeof import("@tanstack/react-query")>()),
    useQueryClient: () => ({ invalidateQueries: async () => undefined }),
  }));
  vi.doMock("@/i18n", () => ({ useT: () => (key: string) => key, useLocaleChunk: () => true, fill: (t: string) => t, translate: (k: string) => k }));
  vi.doMock("@/components/society/chat/useModelMenuData", () => ({ useModelMenuData: () => undefined }));
  vi.doMock("@/lib/societyChatGroups", async (importOriginal) => ({
    ...(await importOriginal<typeof import("@/lib/societyChatGroups")>()),
    useSocietyChatGroups: () => ({ data: [], isSuccess: true, isError: false, failureCount: 0 }),
  }));
  vi.doMock("@/components/society/data", () => ({ useQuickCreateAgent: () => vi.fn(), useSocietyRoster: () => ({ data: { sample: false, agents: [
    { agentId: "jarvis", name: "Lead", tier: "lead", state: "idle" },
    { agentId: "scout", name: "Scout", tier: "specialist", state: "waiting" },
  ] }, isLoading: false }) }));
  vi.doMock("@/components/society/card/AgentCardOverlay", () => ({ AgentCardOverlay: ({ agent }: any) => <div data-testid="workspace">{agent.name}</div> }));
  vi.doMock("@/components/society/roster/RosterRail", () => ({ RosterRail: () => <div data-testid="roster" /> }));
  ({ useEventStore } = await import("@/store/events"));
  ({ useAgentNavigation } = await import("./agentNavigation"));
  ({ LAST_AGENT_STORAGE_KEY } = await import("./lastAgent"));
  ({ SocietyView } = await import("./SocietyView"));
}, 30_000);
beforeEach(() => {
  reveal.calls = [];
  localStorage.removeItem(LAST_AGENT_STORAGE_KEY);
  useAgentNavigation.setState({ request: null, onScreen: null });
  useEventStore.setState({ activeSection: "agents" });
});
afterEach(() => cleanup());
afterAll(() => {
  vi.doUnmock("./agentNavigation");
  vi.doUnmock("@/hooks/useAppInstance");
  vi.doUnmock("@tanstack/react-query");
  vi.doUnmock("@/i18n");
  vi.doUnmock("@/components/society/chat/useModelMenuData");
  vi.doUnmock("@/lib/societyChatGroups");
  vi.doUnmock("@/components/society/data");
  vi.doUnmock("@/components/society/card/AgentCardOverlay");
  vi.doUnmock("@/components/society/roster/RosterRail");
  vi.resetModules();
});

it("keeps the caption clear of the bell", () => {
  render(<SocietyView />);
  expect(screen.queryByTestId("mode-switch")).toBeNull();
  expect(screen.queryByTestId("attention-bell")).toBeNull();
});

it("opens the requested agent and reveals the card", async () => {
  render(<SocietyView />);
  expect(screen.getByTestId("workspace").textContent).toBe("Lead");
  act(() => useAgentNavigation.setState({ request: { agentId: "scout", sessionId: "society:scout", cardRef: "q1", kind: "question", nonce: 1 } }));
  await waitFor(() => expect(screen.getByTestId("workspace").textContent).toBe("Scout"));
  expect(reveal.calls).toEqual([{ cardRef: "q1", kind: "question" }]);
  expect(useAgentNavigation.getState().request).toBeNull();
  expect(useAgentNavigation.getState().onScreen).toEqual({ agentId: "scout" });
});

it("drops a request for an agent that is not on the roster", async () => {
  render(<SocietyView />);
  act(() => useAgentNavigation.setState({ request: { agentId: "gone", cardRef: "x", kind: "approval", nonce: 2 } }));
  await waitFor(() => expect(useAgentNavigation.getState().request).toBeNull());
  expect(screen.getByTestId("workspace").textContent).toBe("Lead");
  expect(reveal.calls).toEqual([]);
});

it("forgets the agent on screen when the view goes away", () => {
  const view = render(<SocietyView />);
  expect(useAgentNavigation.getState().onScreen).toEqual({ agentId: "jarvis" });
  view.unmount();
  expect(useAgentNavigation.getState().onScreen).toBeNull();
});
