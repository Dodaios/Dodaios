import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";

import type { IdeProject } from "@/lib/agenticIdeApi";

let SidebarHead: typeof import("@/components/layout/SidebarHead").SidebarHead;
let useAgentChatStore: typeof import("@/store/agentChat").useAgentChatStore;
let useEventStore: typeof import("@/store/events").useEventStore;
let useHomeStore: typeof import("@/store/home").useHomeStore;
let useIdeProjectsStore: typeof import("@/store/ideProjects").useIdeProjectsStore;
let useIdeThreadsStore: typeof import("@/store/ideThreads").useIdeThreadsStore;
let useQuickSwitcher: typeof import("@/store/quickSwitcher").useQuickSwitcher;
let useQuickSwitchSettings: typeof import("@/store/quickSwitchSettings").useQuickSwitchSettings;
let useThreadSearchStore: typeof import("@/store/threadSearch").useThreadSearchStore;

const project = (id: string, more: Partial<IdeProject> = {}) => ({ id, path: `/work/${id}`, name: id, color: null, pinned: false, archived: false, scratch: false,
  created_at: 0, last_opened_at: 0, exists: true, chats: 0, workspaces: [], ...more }) as unknown as IdeProject;

// The menu is its own chunk; fetching it once here keeps its first load out of a test's time limit.
beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/hooks/useVoiceMode", () => ({
    useVoiceMode: () => ({ activeProvider: null, activeProviderLabel: null, activeModel: null, sessionActive: false, activeSessionProvider: "", activeSessionModel: "" }),
  }));
  ({ SidebarHead } = await import("@/components/layout/SidebarHead"));
  ({ useAgentChatStore } = await import("@/store/agentChat"));
  ({ useEventStore } = await import("@/store/events"));
  ({ useHomeStore } = await import("@/store/home"));
  ({ useIdeProjectsStore } = await import("@/store/ideProjects"));
  ({ useIdeThreadsStore } = await import("@/store/ideThreads"));
  ({ useQuickSwitcher } = await import("@/store/quickSwitcher"));
  ({ useQuickSwitchSettings } = await import("@/store/quickSwitchSettings"));
  ({ useThreadSearchStore } = await import("@/store/threadSearch"));
  await import("@/components/layout/SidebarMenu");
});

afterAll(() => {
  vi.doUnmock("@/hooks/useVoiceMode");
  vi.resetModules();
});
beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  useEventStore.setState({ activeSection: "visualization", assistantName: "George", connected: true, voiceReady: true, voiceState: "idle" });
  useHomeStore.setState({ agentChatId: null });
  useAgentChatStore.setState({ activeSessionId: "lead", opening: false });
  useIdeProjectsStore.setState({ projects: [project("p1"), project("p2", { pinned: true })], action: null });
  useIdeThreadsStore.setState({ layout: "grid", selection: { projectId: "", sessionId: null } });
  useThreadSearchStore.setState({ open: false });
  useQuickSwitchSettings.setState({ enabled: true });
  useQuickSwitcher.setState({ open: false });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  useIdeThreadsStore.setState({
    layout: "threads",
    selection: { projectId: "", sessionId: null },
    beforeTeamDraft: null,
    pane: null,
    split: [],
    mainAt: 0,
  });
});

const openMenu = async () => {
  fireEvent.click(screen.getByTestId("sidebar-title"));
  return screen.findByTestId("sidebar-menu");
};

it("leads the list with two rows alone: a new chat, then the assistant, the same height", () => {
  render(<SidebarHead />);
  const rows = ["sidebar-new-chat", "sidebar-assistant"].map((id) => screen.getByTestId(id));
  expect(rows[0].compareDocumentPosition(rows[1]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(rows.map((row) => row.textContent)).toEqual(["New chat", "George"]);
  for (const row of rows) expect(row.className).toContain("h-[30px]");
  // What one starts now and then is behind the title, not a row of its own.
  expect(screen.queryByText("New team thread")).toBeNull();
  expect(screen.queryByText("Dodaios Live")).toBeNull();
  // Search is one small icon: it says its name without printing it.
  const search = screen.getByRole("button", { name: "Search" });
  expect(search.textContent).toBe("");
  fireEvent.click(search);
  expect(useThreadSearchStore.getState().open).toBe(true);
});

it("starts a new chat from any page, in the pinned project when none is in view", () => {
  render(<SidebarHead />);
  fireEvent.click(screen.getByTestId("sidebar-new-chat"));
  expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p2", sessionId: null });
  expect(useIdeThreadsStore.getState().layout).toBe("threads");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");

  // The project in view wins over the pinned one.
  act(() => useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } }));
  fireEvent.click(screen.getByTestId("sidebar-new-chat"));
  expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: null });
});

it("asks for a folder first when there is no project to start in", () => {
  useIdeProjectsStore.setState({ projects: [project("old", { archived: true })] });
  render(<SidebarHead />);
  fireEvent.click(screen.getByTestId("sidebar-new-chat"));
  expect(useIdeProjectsStore.getState().action?.kind).toBe("connect-project");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");
});

it("keeps a team thread, Dodaios Live, a new folder and the quick switcher behind the title", async () => {
  render(<SidebarHead />);
  fireEvent.click(within(await openMenu()).getByRole("menuitem", { name: "New team thread" }));
  expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p2", sessionId: null, team: "new" });
  expect(screen.queryByTestId("sidebar-menu")).toBeNull();

  act(() => useEventStore.setState({ activeSection: "chats" }));
  fireEvent.click(within(await openMenu()).getByRole("menuitem", { name: "Dodaios Live" }));
  expect(useIdeProjectsStore.getState().action?.kind).toBe("toggle-voice");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");

  fireEvent.click(within(await openMenu()).getByRole("menuitem", { name: "Connect project" }));
  expect(useIdeProjectsStore.getState().action?.kind).toBe("connect-project");

  fireEvent.click(within(await openMenu()).getByRole("menuitem", { name: "Quick switcher" }));
  expect(useQuickSwitcher.getState().open).toBe(true);
});

it("leaves the quick switcher out of the menu while it is switched off", async () => {
  useQuickSwitchSettings.setState({ enabled: false });
  render(<SidebarHead />);
  expect(within(await openMenu()).queryByRole("menuitem", { name: "Quick switcher" })).toBeNull();
});
