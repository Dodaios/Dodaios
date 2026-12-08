import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";

const app = { instance: { name: "default", isDev: false } };
const groupsState = { groups: [] as Array<{ group_id: string; name: string; members: string[] }> };
const quick = { create: vi.fn(async (): Promise<{ agentId: string }> => ({ agentId: "specialist" })) };

let LAST_AGENT_STORAGE_KEY: typeof import("./lastAgent").LAST_AGENT_STORAGE_KEY;
let SocietyView: typeof import("./SocietyView").SocietyView;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/hooks/useAppInstance", () => ({ useAppInstance: () => app.instance }));
  vi.doMock("@tanstack/react-query", async (importOriginal) => ({
    ...(await importOriginal<typeof import("@tanstack/react-query")>()),
    useQueryClient: () => ({ invalidateQueries: async () => undefined }),
  }));
  vi.doMock("@/i18n", () => ({ useT: () => (key: string) => key, useLocaleChunk: () => true }));
  vi.doMock("@/components/society/chat/useModelMenuData", () => ({ useModelMenuData: () => undefined }));
  vi.doMock("@/lib/societyChatGroups", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/societyChatGroups")>()), useSocietyChatGroups: () => ({ data: groupsState.groups, isSuccess: true, isError: false, failureCount: 0 }) }));
  vi.doMock("@/components/society/chat/ChatGroupPanel", () => ({ ChatGroupPanel: ({ group, onOpenAgent }: any) => <div data-testid="group-workspace">{group.name}<button onClick={() => onOpenAgent("specialist")}>Open member</button></div> }));
  vi.doMock("@/components/society/data", () => ({ useQuickCreateAgent: () => quick.create, useSocietyRoster: () => ({ data: { sample: false, agents: [
    { agentId: "lead", name: "Lead", tier: "lead", state: "idle" },
    { agentId: "specialist", name: "Specialist", tier: "specialist", state: "idle" },
  ] }, isLoading: false }) }));
  vi.doMock("@/components/society/card/AgentCardOverlay", () => ({ AgentCardOverlay: ({ agent, embedded, onSelectAgent, onSelectGroup, onCreate, railHeader }: any) => (
    <div data-testid="workspace" data-embedded={String(embedded)}>
      {railHeader}
      <span>{agent.name}</span><input aria-label="Draft" />
      <button onClick={() => onSelectAgent("specialist")}>Select specialist</button>
      <button onClick={() => onSelectGroup?.("team")}>Open group</button>
      <button onClick={onCreate}>Create agent</button>
    </div>
  ) }));
  vi.doMock("@/components/society/roster/RosterRail", () => ({ RosterRail: () => <div data-testid="roster" /> }));
  ({ LAST_AGENT_STORAGE_KEY } = await import("./lastAgent"));
  ({ SocietyView } = await import("./SocietyView"));
});

afterAll(() => {
  vi.doUnmock("@/hooks/useAppInstance");
  vi.doUnmock("@tanstack/react-query");
  vi.doUnmock("@/i18n");
  vi.doUnmock("@/components/society/chat/useModelMenuData");
  vi.doUnmock("@/lib/societyChatGroups");
  vi.doUnmock("@/components/society/chat/ChatGroupPanel");
  vi.doUnmock("@/components/society/data");
  vi.doUnmock("@/components/society/card/AgentCardOverlay");
  vi.doUnmock("@/components/society/roster/RosterRail");
  vi.resetModules();
});

beforeEach(() => {
  app.instance = { name: "default", isDev: false }; groupsState.groups = [];
  quick.create.mockReset(); quick.create.mockResolvedValue({ agentId: "specialist" });
});

const initialUrl = window.location.href;
afterEach(() => { cleanup(); window.history.replaceState(null, "", initialUrl); localStorage.removeItem(LAST_AGENT_STORAGE_KEY); });

it("defaults to the embedded Agents workspace even with a saved legacy ledger preference", () => {
  localStorage.setItem("jarvis.agents.mode.v2", "ledger");
  render(<SocietyView />);
  expect(screen.getByTestId("workspace").getAttribute("data-embedded")).toBe("true");
  expect(screen.getByText("Lead")).toBeTruthy();
  expect(screen.queryByTestId("map")).toBeNull();
  localStorage.removeItem("jarvis.agents.mode.v2");
});

it("opens a group from the agent rail and returns to an individual member chat", () => {
  groupsState.groups = [{ group_id: "team", name: "Launch team", members: ["specialist"] }];
  render(<SocietyView />);
  fireEvent.click(screen.getByText("Open group"));
  expect(screen.getByTestId("group-workspace").textContent).toContain("Launch team");
  fireEvent.click(screen.getByText("Open member"));
  expect(screen.getByTestId("workspace").textContent).toContain("Specialist");
});

it("restores the most recently selected agent after the view is remounted", () => {
  const firstVisit = render(<SocietyView />);
  fireEvent.click(screen.getByText("Select specialist"));
  expect(localStorage.getItem(LAST_AGENT_STORAGE_KEY)).toBe("specialist");

  firstVisit.unmount();
  render(<SocietyView />);

  expect(screen.getByText("Specialist")).toBeTruthy();
});

it("one click creates an agent and opens its chat", async () => {
  render(<SocietyView />);
  expect(screen.getByText("Lead")).toBeTruthy();
  fireEvent.click(screen.getByText("Create agent"));
  expect(await screen.findByText("Specialist")).toBeTruthy();
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("shows a failed one-click creation instead of inventing a row", async () => {
  quick.create.mockRejectedValueOnce(new Error("no seat connected"));
  render(<SocietyView />);
  fireEvent.click(screen.getByText("Create agent"));
  expect((await screen.findByRole("alert")).textContent).toBe("no seat connected");
  expect(screen.getByText("Lead")).toBeTruthy();
});


it("navigates back through the window caption instead of a sections toggle", () => {
  render(<SocietyView />);
  expect(screen.queryByRole("button", { name: "society.world.toggle_sections" })).toBeNull();
  expect(screen.queryByRole("button", { name: "settings_hub.back_to_app" })).toBeNull();
  // The caption back button leaves this fullscreen section. The sidebar toggle is gone,
  // and nothing of this page rides in the caption.
  expect(screen.queryByTestId("mode-switch")).toBeNull();
  expect(screen.queryByRole("tab", { name: "society.shell.mode_verse" })).toBeNull();
});
