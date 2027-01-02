import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { AgentChatSession } from "@/lib/agentChatApi";
import type { IdeProject } from "@/lib/agenticIdeApi";
import type { TeamThreadRow } from "@/lib/teamThreadsApi";
import { SidebarHead } from "@/components/layout/SidebarHead";
import { useEventStore } from "@/store/events";
import { useHomeStore } from "@/store/home";
import { useAgentChatStore } from "@/store/agentChat";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useSidebarFiltersStore } from "@/store/sidebarFilters";
import { useThreadFlagsStore } from "@/store/threadFlags";
import { useThreadSearchStore } from "@/store/threadSearch";
import { useThreadChatStore } from "./threadModel";

const teamFixture = vi.hoisted(() => ({ rows: [] as TeamThreadRow[] }));

vi.mock("@/hooks/useVoiceMode", () => ({
  useVoiceMode: () => ({
    activeProvider: null,
    activeProviderLabel: null,
    activeModel: null,
    sessionActive: false,
    activeSessionProvider: "",
    activeSessionModel: "",
  }),
}));
vi.mock("@/lib/teamThreadsApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/teamThreadsApi")>()),
  useTeamThreads: () => ({ data: teamFixture.rows }),
}));
vi.mock("../useSessionGitHub", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../useSessionGitHub")>()),
  useThreadGitHub: () => ({ status: null, pending: false }),
}));

import { ThreadTree } from "./ThreadTree";

const NOW = Date.now();

const project = (id: string, name: string) =>
  ({
    id,
    path: `/work/${id}`,
    name,
    color: null,
    pinned: false,
    archived: false,
    scratch: false,
    created_at: 0,
    last_opened_at: 0,
    exists: true,
    chats: 0,
    workspaces: [],
  }) as unknown as IdeProject;

const makeSession = (
  id: string,
  title: string,
  projectId: string,
  hoursAgo: number,
  more: Partial<AgentChatSession> = {},
) =>
  ({
    session_id: id,
    title,
    provider: "runner-default",
    model: "",
    effort: "",
    cwd: `/work/${projectId}`,
    permission_mode: "",
    vendor_session: null,
    created_ms: 0,
    updated_ms: NOW - hoursAgo * 3600 * 1000,
    last_message_ms: NOW - hoursAgo * 3600 * 1000,
    message_count: 2,
    preview: "",
    ...more,
  }) as AgentChatSession;

function renderSidebar() {
  return render(
    <div>
      <SidebarHead />
      <ThreadTree />
    </div>,
  );
}

beforeEach(() => {
  teamFixture.rows = [];
  localStorage.clear();
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  Element.prototype.scrollIntoView ??= () => {};
  useEventStore.setState({ activeSection: "agentic-ide", assistantName: "Dodaios" });
  useHomeStore.setState({ agentChatId: null });
  useAgentChatStore.setState({ activeSessionId: null, opening: false });
  useThreadSearchStore.setState({ open: false });
  useSidebarFiltersStore.setState({ states: [], flags: "none", environment: "all" });
  useThreadFlagsStore.setState({ flags: { s_run: "red", s_old: "blue" }, names: {} });
  useIdeProjectsStore.setState({
    projects: [project("p1", "Alpha"), project("p2", "Beta"), project("p3", "IdleProj")],
    activeWorkspaceId: null,
    loaded: true,
    viewLive: true,
    action: null,
  });
  useIdeThreadsStore.setState({
    layout: "threads",
    selection: { projectId: "", sessionId: null },
    projectOf: {},
    seen: { s_unseen: NOW - 40 * 3600 * 1000 },
    archived: {},
    pinned: {},
    threadOrder: {},
    split: [],
    pane: null,
  });
  useThreadChatStore.setState({
    sessions: [
      makeSession("s_run", "Build API", "p1", 1, { running: true, provider: "runner-a" }),
      makeSession("s_wait", "Approve migration", "p2", 2, {
        pending_approvals: ["ap1"],
        provider: "runner-b",
      }),
      makeSession("s_unseen", "Review summary", "p1", 30, { provider: "runner-c" }),
      makeSession("s_old", "Legacy cleanup", "p3", 72, { provider: "runner-d" }),
    ],
    activeSessionId: null,
    loadSessions: vi.fn().mockResolvedValue(undefined),
    loadCatalog: vi.fn().mockResolvedValue(undefined),
  });
});

it("updates team counts while the filter menu is open", () => {
  const view = renderSidebar();
  fireEvent.click(screen.getByTestId("sidebar-filter"));
  const menu = screen.getByTestId("sidebar-filter-menu");
  expect(within(menu).getByTestId("sidebar-filter-state-in_progress-count").textContent).toBe("1");

  teamFixture.rows = [{
    team_id: "team-1",
    title: "Ship team",
    cwd: "/work/p1",
    state: "running",
    updated_ms: NOW,
  } as TeamThreadRow];
  view.rerender(<div><SidebarHead /><ThreadTree /></div>);

  expect(within(menu).getByTestId("sidebar-filter-state-in_progress-count").textContent).toBe("2");
});

it("focuses the menu on open and restores focus to its trigger on Escape", () => {
  renderSidebar();
  const trigger = screen.getByTestId("sidebar-filter");
  fireEvent.click(trigger);
  const menu = screen.getByTestId("sidebar-filter-menu");
  expect(document.activeElement).toBe(within(menu).getByTestId("sidebar-filter-state-in_progress"));

  fireEvent.keyDown(window, { key: "Escape" });
  expect(screen.queryByTestId("sidebar-filter-menu")).toBeNull();
  expect(document.activeElement).toBe(trigger);
});

it("offers filter recovery when a saved filter has no projects to show", () => {
  useIdeProjectsStore.setState({ projects: [], loaded: true });
  useThreadChatStore.setState({ sessions: [] });
  useSidebarFiltersStore.getState().toggleState("in_progress");

  renderSidebar();
  expect(screen.getByTestId("sidebar-filter-empty")).toBeTruthy();
  expect(screen.getByTestId("sidebar-filter-summary").textContent).toContain("0 of 0");
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("reopens a folder collapsed during filtering when a new thread starts in it", () => {
  renderSidebar();
  act(() => useSidebarFiltersStore.getState().toggleState("in_progress"));
  fireEvent.click(screen.getByRole("button", { name: "Collapse Alpha" }));
  expect(screen.queryByTestId("thread-row-s_run")).toBeNull();

  fireEvent.click(screen.getByTestId("thread-new-p1"));
  expect(screen.getByTestId("thread-row-s_run")).toBeTruthy();
});

it("does not offer Start a thread in a folder that is listed only for a matching team", () => {
  teamFixture.rows = [
    { team_id: "tm_run", title: "Running team", cwd: "/work/p3", state: "running", updated_ms: NOW } as unknown as TeamThreadRow,
  ];
  renderSidebar();
  act(() => useSidebarFiltersStore.getState().toggleState("in_progress"));

  expect(screen.getByTestId("team-thread-row-tm_run")).toBeTruthy();
  expect(screen.queryByText("Start a thread")).toBeNull();
});

it("hides team rows when a flag filter is active", () => {
  teamFixture.rows = [
    { team_id: "tm_run", title: "Running team", cwd: "/work/p1", state: "running", updated_ms: NOW } as unknown as TeamThreadRow,
  ];
  renderSidebar();
  act(() => useSidebarFiltersStore.getState().toggleAnyFlag());

  expect(screen.getByTestId("thread-row-s_run")).toBeTruthy();
  expect(screen.queryByTestId("team-thread-row-tm_run")).toBeNull();
});

it("keeps the popover closed after a round trip through the grid layout", () => {
  renderSidebar();
  fireEvent.click(screen.getByTestId("sidebar-filter"));
  expect(screen.getByTestId("sidebar-filter-menu")).toBeTruthy();

  act(() => useIdeThreadsStore.setState({ layout: "grid" }));
  act(() => useIdeThreadsStore.setState({ layout: "threads" }));
  expect(screen.queryByTestId("sidebar-filter-menu")).toBeNull();
});

it("returns keyboard focus to the filter button when a chip, the bar Clear, or the menu Clear unmounts", () => {
  renderSidebar();
  const trigger = screen.getByTestId("sidebar-filter");

  act(() => useSidebarFiltersStore.getState().toggleState("in_progress"));
  fireEvent.click(within(screen.getByTestId("sidebar-active-chip-state-in_progress")).getByRole("button"));
  expect(document.activeElement).toBe(trigger);

  act(() => useSidebarFiltersStore.getState().toggleState("in_progress"));
  fireEvent.click(screen.getByTestId("sidebar-filter-clear"));
  expect(document.activeElement).toBe(trigger);

  act(() => useSidebarFiltersStore.getState().toggleState("in_progress"));
  fireEvent.click(trigger);
  fireEvent.click(screen.getByTestId("sidebar-filter-clear-menu"));
  expect(screen.queryByTestId("sidebar-filter-menu")).toBeNull();
  expect(document.activeElement).toBe(trigger);
});

it("drops archived threads from the menu counts and the summary together", () => {
  useIdeThreadsStore.setState({ archived: { s_run: 1 } });
  renderSidebar();
  fireEvent.click(screen.getByTestId("sidebar-filter"));
  const menu = screen.getByTestId("sidebar-filter-menu");
  expect(within(menu).getByTestId("sidebar-filter-state-in_progress-count").textContent).toBe("0");
  expect(within(menu).getByTestId("sidebar-filter-state-waiting_on_you-count").textContent).toBe("1");

  fireEvent.click(within(menu).getByTestId("sidebar-filter-state-waiting_on_you"));
  expect(screen.getByTestId("sidebar-filter-summary").textContent).toContain("1 of 3");
});

it("filters by state and flag with live counts, active chips, custom flag names, and clear", () => {
  useThreadFlagsStore.getState().renameFlag("red", "Ship today");
  renderSidebar();

  // Idle state: filter button visible, active strip absent.
  expect(screen.queryByTestId("sidebar-active-filters")).toBeNull();
  fireEvent.click(screen.getByTestId("sidebar-filter"));

  const menu = screen.getByTestId("sidebar-filter-menu");
  expect(within(menu).getByTestId("sidebar-filter-state-in_progress-count").textContent).toBe("1");
  expect(within(menu).getByTestId("sidebar-filter-state-waiting_on_you-count").textContent).toBe("1");
  expect(within(menu).getByTestId("sidebar-filter-state-attention-count").textContent).toBe("2");
  expect(within(menu).getByTestId("sidebar-filter-state-recent-count").textContent).toBe("2");
  expect(within(menu).getByTestId("sidebar-filter-flag-any-count").textContent).toBe("2");
  expect(within(menu).getByTestId("sidebar-filter-flag-red").textContent).toContain("Ship today");

  // Select "In progress": only p1/s_run stays visible; Beta and IdleProj hide.
  fireEvent.click(within(menu).getByTestId("sidebar-filter-state-in_progress"));
  expect(screen.getByTestId("thread-row-s_run")).toBeTruthy();
  expect(screen.queryByTestId("thread-row-s_wait")).toBeNull();
  expect(screen.queryByTestId("thread-project-p2")).toBeNull();
  expect(screen.queryByTestId("thread-project-p3")).toBeNull();
  expect(screen.getByTestId("sidebar-filter-badge").textContent).toBe("1");
  expect(screen.getByTestId("sidebar-filter-summary").textContent).toContain("1 of 4");

  // Add "Waiting on you" (OR within states): Beta reappears with s_wait.
  fireEvent.click(within(menu).getByTestId("sidebar-filter-state-waiting_on_you"));
  expect(screen.getByTestId("thread-row-s_run")).toBeTruthy();
  expect(screen.getByTestId("thread-row-s_wait")).toBeTruthy();
  expect(screen.getByTestId("sidebar-filter-badge").textContent).toBe("2");

  // Intersect with custom red flag "Ship today" (AND across states & flags): only s_run stays.
  fireEvent.click(within(menu).getByTestId("sidebar-filter-flag-red"));
  expect(screen.getByTestId("thread-row-s_run")).toBeTruthy();
  expect(screen.queryByTestId("thread-row-s_wait")).toBeNull();
  expect(screen.getByTestId("sidebar-active-chip-flag-red").textContent).toContain("Ship today");

  // Close popover via Escape, then remove the red chip from the active bar -> s_wait comes back.
  fireEvent.keyDown(window, { key: "Escape" });
  expect(screen.queryByTestId("sidebar-filter-menu")).toBeNull();
  const removeRed = within(screen.getByTestId("sidebar-active-chip-flag-red")).getByRole("button");
  fireEvent.click(removeRed);
  expect(screen.getByTestId("thread-row-s_wait")).toBeTruthy();

  // Clear all filters restores full list and hides the active strip.
  fireEvent.click(screen.getByTestId("sidebar-filter-clear"));
  expect(screen.queryByTestId("sidebar-active-filters")).toBeNull();
  expect(screen.getByTestId("thread-row-s_old")).toBeTruthy();
});

it("auto-expands collapsed projects without mutating saved expansion and lifts the fold limit", () => {
  // Five running threads in p1 (> FOLD_STAGES[0] = 3).
  useThreadChatStore.setState({
    sessions: Array.from({ length: 5 }, (_, i) =>
      makeSession(`r${i}`, `Run task ${i}`, "p1", 1, { running: true }),
    ),
  });
  renderSidebar();

  // Fold limit shows only 3 initially, then collapse p1 manually.
  expect(screen.queryByTestId("thread-row-r4")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Collapse Alpha" }));
  expect(screen.queryByTestId("thread-row-r0")).toBeNull();
  const savedExpansion = localStorage.getItem("jarvis.ide.threadExpansion.v2");

  // Enabling "In progress" auto-expands Alpha AND lifts the fold limit so all 5 show.
  act(() => useSidebarFiltersStore.getState().toggleState("in_progress"));
  for (let i = 0; i < 5; i++) {
    expect(screen.getByTestId(`thread-row-r${i}`)).toBeTruthy();
  }
  expect(localStorage.getItem("jarvis.ide.threadExpansion.v2")).toBe(savedExpansion);

  // A filtered folder can still be collapsed temporarily without changing the saved preference.
  fireEvent.click(screen.getByRole("button", { name: "Collapse Alpha" }));
  expect(screen.queryByTestId("thread-row-r0")).toBeNull();
  expect(localStorage.getItem("jarvis.ide.threadExpansion.v2")).toBe(savedExpansion);
  fireEvent.click(screen.getByRole("button", { name: "Expand Alpha" }));
  expect(screen.getByTestId("thread-row-r0")).toBeTruthy();

  // Clearing filters restores the manually collapsed folder.
  fireEvent.click(screen.getByTestId("sidebar-filter-clear"));
  expect(screen.queryByTestId("thread-row-r0")).toBeNull();
});

it("retains the Archived section in a project with a matching live thread", () => {
  useIdeThreadsStore.setState({ archived: { s_unseen: 1 } });
  renderSidebar();
  act(() => useSidebarFiltersStore.getState().toggleState("in_progress"));

  expect(screen.getByTestId("thread-row-s_run")).toBeTruthy();
  expect(screen.getByTestId("thread-archived-p1")).toBeTruthy();
  expect(screen.queryByTestId("thread-archived-p2")).toBeNull();
  fireEvent.click(screen.getByTestId("thread-archived-p1"));
  expect(screen.getByTestId("thread-archived-row-s_unseen")).toBeTruthy();
  expect(screen.getByTestId("sidebar-filter-summary").textContent).toContain("1 of 3");
});

it("hides the inactive Show less control while filtered", () => {
  useThreadChatStore.setState({ sessions: Array.from({ length: 5 }, (_, i) =>
    makeSession(`r${i}`, `Run task ${i}`, "p1", 1, { running: true })) });
  renderSidebar();
  fireEvent.click(screen.getByRole("button", { name: /Show \d+ more/ }));
  expect(screen.getByRole("button", { name: "Show less" })).toBeTruthy();
  act(() => useSidebarFiltersStore.getState().toggleState("in_progress"));
  expect(screen.queryByRole("button", { name: "Show less" })).toBeNull();
  fireEvent.click(screen.getByTestId("sidebar-filter-clear"));
  expect(screen.getByRole("button", { name: "Show less" })).toBeTruthy();
});

it("renders only matching team rows alongside filtered threads", () => {
  teamFixture.rows = [
    { team_id: "tm_run", title: "Running team", cwd: "/work/p1", state: "running", updated_ms: NOW } as unknown as TeamThreadRow,
    { team_id: "tm_idle", title: "Idle team", cwd: "/work/p2", state: "idle", updated_ms: NOW } as unknown as TeamThreadRow,
  ];
  renderSidebar();
  act(() => useSidebarFiltersStore.getState().toggleState("in_progress"));

  expect(screen.getByTestId("team-thread-row-tm_run")).toBeTruthy();
  expect(screen.queryByTestId("team-thread-row-tm_idle")).toBeNull();
  expect(screen.getByTestId("sidebar-filter-summary").textContent).toContain("2 of 6");
});

it("counts only sessions in the selected environment", () => {
  useThreadChatStore.setState({ sessions: [
    makeSession("local_run", "Local work", "p1", 1, { running: true }),
    makeSession("remote_idle", "Remote work", "p1", 1, { computer_id: "remote-1" }),
  ] });
  renderSidebar();
  act(() => useSidebarFiltersStore.getState().setEnvironment("remote-1"));
  fireEvent.click(screen.getByTestId("sidebar-filter"));
  expect(screen.getByTestId("sidebar-filter-state-in_progress-count").textContent).toBe("0");
  expect(screen.getByTestId("sidebar-filter-state-recent-count").textContent).toBe("1");
  act(() => useSidebarFiltersStore.getState().toggleState("in_progress"));
  expect(screen.getByTestId("sidebar-filter-summary").textContent).toContain("0 of 1");
});

it("filters pinned threads and renders a calm empty state with one-click reset when nothing matches", () => {
  useIdeThreadsStore.setState({ pinned: { s_old: 100 } });
  renderSidebar();
  expect(screen.getByTestId("thread-pinned-row-s_old")).toBeTruthy();

  // In progress + Blue flag has zero matches (s_run is red, s_old is blue & idle).
  act(() => {
    useSidebarFiltersStore.getState().toggleState("in_progress");
    useSidebarFiltersStore.getState().toggleFlagKind("blue");
  });
  expect(screen.queryByTestId("thread-tree-pinned")).toBeNull();
  expect(screen.getByTestId("sidebar-filter-empty")).toBeTruthy();
  expect(screen.getByTestId("sidebar-filter-summary").textContent).toContain("0 of 4");

  fireEvent.click(screen.getByTestId("sidebar-filter-empty-clear"));
  expect(screen.queryByTestId("sidebar-filter-empty")).toBeNull();
  expect(screen.getByTestId("thread-pinned-row-s_old")).toBeTruthy();
});
