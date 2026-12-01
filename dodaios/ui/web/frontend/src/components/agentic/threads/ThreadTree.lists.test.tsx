import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { AgentChatSession } from "@/lib/agentChatApi";
import type { IdeProject } from "@/lib/agenticIdeApi";
import type { TeamThreadRow } from "@/lib/teamThreadsApi";
import { useEventStore } from "@/store/events";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useThreadChatStore } from "./threadModel";

const teams = vi.hoisted(() => ({ rows: [] as unknown[] }));
vi.mock("@/lib/teamThreadsApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/teamThreadsApi")>()),
  useTeamThreads: () => ({ data: teams.rows }),
}));
vi.mock("../useSessionGitHub", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../useSessionGitHub")>()),
  useThreadGitHub: () => ({ status: null, pending: false }),
}));

import { ThreadTree } from "./ThreadTree";

const NOW = Date.now();
const project = (id: string, name: string) => ({ id, path: `/work/${id}`, name, color: null, pinned: false, archived: false, scratch: false,
  created_at: 0, last_opened_at: 0, exists: true, chats: 0, workspaces: [] }) as unknown as IdeProject;

const session = (id: string, title: string, projectId: string, minutesAgo: number, more: Partial<AgentChatSession> = {}) => ({
  session_id: id, title, provider: "claude", model: "", effort: "", cwd: `/work/${projectId}`,
  permission_mode: "", vendor_session: null, created_ms: 0, updated_ms: NOW - minutesAgo * 60_000,
  message_count: 1, preview: "", ...more }) as AgentChatSession;

const ids = (container: HTMLElement, prefix: string) =>
  [...container.querySelectorAll(`[data-testid^="${prefix}"]`)].map((node) => node.getAttribute("data-testid")?.slice(prefix.length));

beforeEach(() => {
  localStorage.clear();
  teams.rows = [];
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  useEventStore.setState({ activeSection: "chats" });
  // The store holds the projects; the list reads them itself only while no view does.
  useIdeProjectsStore.setState({ projects: [project("p1", "App"), project("p2", "Site")], activeWorkspaceId: null, viewLive: true, action: null });
  useIdeThreadsStore.setState({ layout: "threads", selection: { projectId: "", sessionId: null }, projectOf: {}, seen: {}, archived: {}, pinned: {}, threadOrder: {}, split: [] });
  useThreadChatStore.setState({
    sessions: [
      session("old", "Old work", "p1", 300),
      session("busy", "Build the importer", "p2", 5, { running: true }),
      session("news", "Review the pull request", "p1", 20),
      session("asks", "Rename the module", "p2", 40, { pending_questions: [{}] } as unknown as Partial<AgentChatSession>),
    ],
    activeSessionId: null,
    loadSessions: vi.fn().mockResolvedValue(undefined), loadCatalog: vi.fn().mockResolvedValue(undefined),
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("groups the list like the reference: what one starts, then projects as folders, then the recent threads of all of them", () => {
  render(<ThreadTree />);
  const tree = screen.getByTestId("ide-thread-tree");
  const order = ["thread-tree-new-thread", "thread-tree-projects", "thread-tree-recent", "sidebar-terminals"].map((id) => screen.getByTestId(id));
  for (let i = 1; i < order.length; i += 1) {
    expect(order[i - 1].compareDocumentPosition(order[i]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  }
  // Nothing pinned yet: no empty heading.
  expect(screen.queryByTestId("thread-tree-pinned")).toBeNull();
  // Folders are shut until opened; their threads show under "Recent", newest activity first, across projects.
  expect(ids(tree, "thread-row-")).toEqual([]);
  expect(ids(screen.getByTestId("thread-tree-recent"), "thread-recent-row-")).toEqual(["busy", "news", "asks", "old"]);
  // Opened, a folder lists its own threads; "Recent" still lists them all.
  fireEvent.click(screen.getByRole("button", { name: "Expand App" }));
  expect(ids(screen.getByTestId("thread-project-p1"), "thread-row-")).toEqual(["news", "old"]);
  expect(ids(screen.getByTestId("thread-tree-recent"), "thread-recent-row-")).toHaveLength(4);
});

it("shows on each row what the thread is doing, from the session itself", () => {
  useIdeThreadsStore.setState({ seen: { news: NOW - 60 * 60_000, old: NOW } });
  render(<ThreadTree />);
  const status = (id: string) => screen.getByTestId(`thread-recent-row-${id}`).querySelector("[data-status]")?.getAttribute("data-status") ?? null;
  expect(status("busy")).toBe("running");
  expect(status("asks")).toBe("question");
  // Changed since it was last looked at.
  expect(status("news")).toBe("unseen");
  expect(status("old")).toBeNull();
  // A shut folder still says that one of its threads is working.
  expect(within(screen.getByTestId("thread-project-header-p2")).getByLabelText("1 working")).toBeTruthy();
});

it("opens a thread in the main area from any page, and marks it only while it is on screen", () => {
  render(<ThreadTree />);
  expect(useEventStore.getState().activeSection).toBe("chats");
  const row = () => within(screen.getByTestId("thread-recent-row-news")).getAllByRole("button")[0];
  expect(row().getAttribute("aria-current")).toBeNull();

  fireEvent.click(row());
  expect(useIdeThreadsStore.getState().selection).toMatchObject({ sessionId: "news", projectId: "p1" });
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");
  expect(useIdeThreadsStore.getState().layout).toBe("threads");
  expect(row().getAttribute("aria-current")).toBe("page");

  // Back with the assistant the thread stays picked, but it is not the page on screen:
  // nothing in the list claims to be, and news in it shows again.
  act(() => {
    useEventStore.setState({ activeSection: "chats" });
    useIdeThreadsStore.setState({ seen: { news: NOW - 60 * 60_000 } });
  });
  expect(row().getAttribute("aria-current")).toBeNull();
  expect(screen.getByTestId("ide-thread-tree").querySelector('[aria-current="page"]')).toBeNull();
  expect(screen.getByTestId("thread-recent-row-news").querySelector('[data-status="unseen"]')).toBeTruthy();
});

it("opens the terminal grid's page and the thread view apart: a thread click leaves the grid for threads", () => {
  act(() => { useEventStore.setState({ activeSection: "agentic-ide" }); useIdeThreadsStore.setState({ layout: "grid" }); });
  render(<ThreadTree />);
  // While the grid is on screen no thread is "the one on screen".
  expect(screen.getByTestId("ide-thread-tree").querySelector('[data-testid^="thread-recent-row-"] [aria-current="page"]')).toBeNull();
  fireEvent.click(within(screen.getByTestId("thread-recent-row-old")).getAllByRole("button")[0]);
  expect(useIdeThreadsStore.getState().layout).toBe("threads");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");
});

it("starts a new thread from the assistant's page: the draft opens in the main area", () => {
  render(<ThreadTree />);
  fireEvent.click(screen.getByTestId("thread-tree-new-thread"));
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");
  expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: null });
  // Its folder opens for it, with the draft's row marked.
  expect(within(screen.getByTestId("thread-project-p1")).getByText("New thread").closest('[aria-current="page"]')).toBeTruthy();
});

it("asks the coding view to connect a folder or toggle the voice bubble, and brings that view on screen for it", () => {
  render(<ThreadTree />);
  fireEvent.click(screen.getByRole("button", { name: "Connect project" }));
  expect(useIdeProjectsStore.getState().action?.kind).toBe("connect-project");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");
  act(() => useEventStore.setState({ activeSection: "chats" }));
  fireEvent.click(screen.getByTestId("thread-tree-voice"));
  expect(useIdeProjectsStore.getState().action?.kind).toBe("toggle-voice");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");
});

it("pins a thread from its menu: it moves under Pinned, leaves Recent, and comes back when unpinned", () => {
  render(<ThreadTree />);
  fireEvent.contextMenu(screen.getByTestId("thread-recent-row-news"));
  fireEvent.click(screen.getByRole("menuitem", { name: "Pin chat" }));
  expect(ids(screen.getByTestId("thread-tree-pinned"), "thread-pinned-row-")).toEqual(["news"]);
  expect(ids(screen.getByTestId("thread-tree-recent"), "thread-recent-row-")).toEqual(["busy", "asks", "old"]);
  expect(Object.keys(JSON.parse(localStorage.getItem("jarvis.agenticIde.threadPinned.v1") ?? "{}"))).toEqual(["news"]);
  // Pinned stands above the projects.
  expect(screen.getByTestId("thread-tree-pinned").compareDocumentPosition(screen.getByTestId("thread-tree-projects")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  // The pinned row opens the thread like any other.
  fireEvent.click(within(screen.getByTestId("thread-pinned-row-news")).getAllByRole("button")[0]);
  expect(useIdeThreadsStore.getState().selection.sessionId).toBe("news");

  fireEvent.contextMenu(screen.getByTestId("thread-pinned-row-news"));
  fireEvent.click(screen.getByRole("menuitem", { name: "Unpin chat" }));
  expect(screen.queryByTestId("thread-tree-pinned")).toBeNull();
  expect(ids(screen.getByTestId("thread-tree-recent"), "thread-recent-row-")).toContain("news");
});

it("takes an archived thread out of Pinned and Recent", () => {
  useIdeThreadsStore.setState({ pinned: { old: 1 } });
  render(<ThreadTree />);
  expect(ids(screen.getByTestId("thread-tree-pinned"), "thread-pinned-row-")).toEqual(["old"]);
  act(() => useIdeThreadsStore.getState().archiveThread("old"));
  expect(screen.queryByTestId("thread-tree-pinned")).toBeNull();
  expect(ids(screen.getByTestId("thread-tree-recent"), "thread-recent-row-")).not.toContain("old");
  expect(useIdeThreadsStore.getState().pinned).toEqual({});
});

it("lists team threads under Recent by their own last activity", () => {
  teams.rows = [{ team_id: "t1", title: "Ship the release", cwd: "/work/p1", mode: "parallel", state: "running", phase: "work", reason: "",
    created_ms: 0, updated_ms: NOW - 10 * 60_000, members: [] } as unknown as TeamThreadRow];
  render(<ThreadTree />);
  const recent = screen.getByTestId("thread-tree-recent");
  const rows = [...recent.querySelectorAll('[data-testid^="thread-recent-row-"], [data-testid^="team-thread-recent-row-"]')].map((node) => node.getAttribute("data-testid"));
  expect(rows).toEqual(["thread-recent-row-busy", "team-thread-recent-row-t1", "thread-recent-row-news", "thread-recent-row-asks", "thread-recent-row-old"]);
  fireEvent.click(screen.getByTestId("team-thread-recent-row-t1"));
  expect(useIdeThreadsStore.getState().selection).toMatchObject({ team: "t1", projectId: "p1" });
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");
});

it("keeps a long list short: twelve recent rows, more a page at a time, and long titles cut with the full one on hover", () => {
  const long = "A very long thread title that would never fit into a sidebar row of any sensible width at all";
  useThreadChatStore.setState({ sessions: [
    session("long", long, "p1", 1),
    ...Array.from({ length: 40 }, (_unused, index) => session(`s${index}`, `Thread ${index}`, "p1", index + 2)),
  ] });
  render(<ThreadTree />);
  const recent = screen.getByTestId("thread-tree-recent");
  expect(ids(recent, "thread-recent-row-")).toHaveLength(12);
  const title = within(screen.getByTestId("thread-recent-row-long")).getByText(long);
  expect(title.className).toContain("truncate");
  expect(title.getAttribute("title")).toBe(long);
  fireEvent.click(screen.getByTestId("thread-tree-recent-more"));
  expect(ids(recent, "thread-recent-row-")).toHaveLength(36);
  fireEvent.click(screen.getByTestId("thread-tree-recent-more"));
  expect(ids(recent, "thread-recent-row-")).toHaveLength(41);
  // All shown: the same button folds the list back.
  fireEvent.click(screen.getByTestId("thread-tree-recent-more"));
  expect(ids(recent, "thread-recent-row-")).toHaveLength(12);
});

it("keeps a long row of folders short, so Recent stays in reach: six folders, the rest behind Show more", () => {
  const many = Array.from({ length: 9 }, (_unused, index) => project(`f${index}`, `Folder ${index}`));
  useIdeProjectsStore.setState({ projects: [...many.slice(0, 8), { ...many[8], pinned: true } as IdeProject] });
  // A folder past the first six that the person opened stays in view.
  localStorage.setItem("jarvis.ide.threadExpansion.v2", JSON.stringify({ f7: true }));
  render(<ThreadTree />);
  const shown = () => ids(screen.getByTestId("thread-tree-projects"), "thread-project-header-");
  // The pinned folder leads; then the stored order; then the open one.
  expect(shown()).toEqual(["f8", "f0", "f1", "f2", "f3", "f4", "f7"]);
  const more = screen.getByTestId("thread-tree-projects-more");
  expect(more.textContent).toBe("Show 2 more");
  fireEvent.click(more);
  expect(shown()).toHaveLength(9);
  expect(screen.getByTestId("thread-tree-projects-more").textContent).toBe("Show less");
  fireEvent.click(screen.getByTestId("thread-tree-projects-more"));
  expect(shown()).toHaveLength(7);
  // A new thread started in a hidden folder brings that folder into view.
  act(() => { useEventStore.setState({ activeSection: "agentic-ide" }); useIdeThreadsStore.getState().newThread("f6"); });
  expect(shown()).toContain("f6");
});

it("says so when nothing is there yet: no project, no Recent heading, no Pinned heading", () => {
  useIdeProjectsStore.setState({ projects: [] });
  useThreadChatStore.setState({ sessions: [] });
  render(<ThreadTree />);
  expect(screen.getByText("Connect a folder to start a project.")).toBeTruthy();
  expect(screen.queryByTestId("thread-tree-recent")).toBeNull();
  expect(screen.queryByTestId("thread-tree-pinned")).toBeNull();
  // With no folder to start in, "New thread" asks for one.
  fireEvent.click(screen.getByTestId("thread-tree-new-thread"));
  expect(useIdeProjectsStore.getState().action?.kind).toBe("connect-project");
});
