import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";
import type { IdeProject } from "@/lib/agenticIdeApi";

let useEventStore: typeof import("@/store/events").useEventStore;
let useIdeProjectsStore: typeof import("@/store/ideProjects").useIdeProjectsStore;
let useIdeThreadsStore: typeof import("@/store/ideThreads").useIdeThreadsStore;
let TerminalsGroup: typeof import("./TerminalsGroup").TerminalsGroup;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("./projectLaunchers", async (importOriginal) => ({
    ...(await importOriginal<typeof import("./projectLaunchers")>()),
    loadLaunchers: vi.fn().mockResolvedValue(null),
  }));
  ({ useEventStore } = await import("@/store/events"));
  ({ useIdeProjectsStore } = await import("@/store/ideProjects"));
  ({ useIdeThreadsStore } = await import("@/store/ideThreads"));
  ({ TerminalsGroup } = await import("./TerminalsGroup"));
});

afterAll(() => {
  vi.doUnmock("./projectLaunchers");
  vi.resetModules();
});

const workspace = (id: string, name: string, status: "open" | "closed" = "open") =>
  ({ id, name, status, live_terminals: status === "open" ? 2 : 0, terminals: 2, restorable: true });
const project = { id: "p1", path: "/work/app", name: "App", color: null, pinned: false, archived: false, scratch: false,
  created_at: 0, last_opened_at: 0, exists: true, chats: 0,
  workspaces: [workspace("w1", "main"), workspace("w2", "fix"), workspace("w3", "old", "closed")] } as unknown as IdeProject;

beforeEach(() => {
  localStorage.clear();
  useEventStore.setState({ activeSection: "chats" });
  useIdeThreadsStore.setState({ layout: "threads" });
  useIdeProjectsStore.setState({ projects: [project], activeWorkspaceId: "w1", pendingWorkspaceId: null, action: null });
});

afterEach(() => cleanup());

it("starts folded and says how many workspaces are open", () => {
  render(<TerminalsGroup />);
  expect(screen.getByTestId("sidebar-terminals-toggle").getAttribute("aria-expanded")).toBe("false");
  expect(screen.getByTestId("sidebar-terminals-count").textContent).toBe("2");
  expect(screen.queryByTestId("ide-project-tree")).toBeNull();
  expect(screen.queryByTestId("sidebar-terminals-options")).toBeNull();
});

it("opens in place, remembers that, and lists the workspaces without claiming one is on screen", async () => {
  render(<TerminalsGroup />);
  fireEvent.click(screen.getByTestId("sidebar-terminals-toggle"));
  expect(await screen.findByTestId("ide-project-tree", undefined, { timeout: 10_000 })).toBeTruthy();
  expect(localStorage.getItem("jarvis.sidebar.terminals.v1")).toBe("true");
  expect(screen.getByTestId("ide-workspace-w1")).toBeTruthy();
  // The assistant's conversation is on screen, not the grid.
  expect(screen.getByTestId("ide-project-tree").querySelector('[aria-current="page"]')).toBeNull();
  // The page did not change by opening the group.
  expect(useEventStore.getState().activeSection).toBe("chats");
}, 20_000);

it("a click on a workspace shows the terminal grid in the main area and marks the workspace", async () => {
  localStorage.setItem("jarvis.sidebar.terminals.v1", "true");
  render(<TerminalsGroup />);
  fireEvent.click(await screen.findByTestId("ide-workspace-w2", undefined, { timeout: 10_000 }));
  expect(useIdeProjectsStore.getState().action).toMatchObject({ kind: "activate-workspace", workspaceId: "w2" });
  expect(useIdeThreadsStore.getState().layout).toBe("grid");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide-classic");
  // The coding view answers the action; once the workspace is active its row is the page on screen.
  act(() => useIdeProjectsStore.setState({ activeWorkspaceId: "w2" }));
  expect(screen.getByTestId("ide-workspace-w2").getAttribute("aria-current")).toBe("page");
  // A thread opened instead takes that mark away again.
  act(() => useIdeThreadsStore.setState({ layout: "threads" }));
  expect(screen.getByTestId("ide-workspace-w2").getAttribute("aria-current")).toBeNull();
}, 20_000);

it("opens by itself when the grid comes on screen some other way", async () => {
  render(<TerminalsGroup />);
  expect(screen.queryByTestId("ide-project-tree")).toBeNull();
  act(() => { useIdeThreadsStore.setState({ layout: "grid" }); useEventStore.setState({ activeSection: "agentic-ide" }); });
  expect(await screen.findByTestId("ide-project-tree", undefined, { timeout: 10_000 })).toBeTruthy();
  expect(screen.getByTestId("ide-workspace-w1").getAttribute("aria-current")).toBe("page");
  // Opened for the moment only: the person's own choice is not overwritten.
  expect(localStorage.getItem("jarvis.sidebar.terminals.v1")).toBeNull();
}, 20_000);

it("keeps the workspace options one click away", async () => {
  localStorage.setItem("jarvis.sidebar.terminals.v1", "true");
  render(<TerminalsGroup />);
  await screen.findByTestId("ide-project-tree", undefined, { timeout: 10_000 });
  fireEvent.click(screen.getByRole("button", { name: "Workspace options" }));
  expect(useIdeProjectsStore.getState().action).toMatchObject({ kind: "workspace-options", workspaceId: "w1" });
  expect(useIdeThreadsStore.getState().layout).toBe("grid");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide-classic");
  // No active workspace, no options to open.
  act(() => useIdeProjectsStore.setState({ activeWorkspaceId: null }));
  expect(screen.queryByRole("button", { name: "Workspace options" })).toBeNull();
}, 20_000);

it("lists the folders that have a workspace; the others stand under Projects only", async () => {
  const bare = { ...project, id: "p2", name: "Notes", path: "/work/notes", workspaces: [] } as unknown as IdeProject;
  useIdeProjectsStore.setState({ projects: [project, bare] });
  localStorage.setItem("jarvis.sidebar.terminals.v1", "true");
  render(<TerminalsGroup />);
  const tree = await screen.findByTestId("ide-project-tree", undefined, { timeout: 10_000 });
  expect(tree.querySelector('[data-testid="ide-project-p1"]')).toBeTruthy();
  expect(tree.querySelector('[data-testid="ide-project-p2"]')).toBeNull();
  expect(screen.queryByTestId("ide-project-tree-empty")).toBeNull();
  // With no workspace anywhere the group says where one is started.
  act(() => useIdeProjectsStore.setState({ projects: [bare], activeWorkspaceId: null }));
  expect(screen.getByTestId("ide-project-tree-empty").textContent).toBe("No terminal workspace yet. Start one from a project's menu.");
}, 20_000);
