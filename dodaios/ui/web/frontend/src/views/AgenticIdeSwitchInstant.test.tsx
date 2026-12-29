import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { create } from "zustand";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { AgenticIdeView } from "./AgenticIdeView";

const api = vi.hoisted(() => ({
  fetchIdeState: vi.fn(),
  fetchIdeProjects: vi.fn(),
  fetchIdeAgents: vi.fn(),
  activateWorkspace: vi.fn(),
  restoreIdeWorkspace: vi.fn(),
  syncAgenticIdeSurface: vi.fn(() => Promise.resolve()),
  pushToast: vi.fn(),
}));
const renders = vi.hoisted(() => new Map<string, number>());

vi.mock("@/lib/agenticIdeApi", () => api);
vi.mock("@/lib/ideViewApi", () => ({ reportIdeView: vi.fn(() => Promise.resolve()) }));
vi.mock("@/lib/chatLibraryApi", () => ({ openProject: vi.fn() }));
vi.mock("@/store/events", () => ({
  useEventStore: Object.assign(
    (select: (value: unknown) => unknown) => select({ pushToast: api.pushToast }),
    { getState: () => ({ pushToast: api.pushToast }) },
  ),
}));
vi.mock("@/components/agentic/VoiceBubble", () => ({ VoiceBubble: () => null, storedVoiceBubbleOpen: () => false, storeVoiceBubbleOpen: vi.fn() }));
vi.mock("@/components/agentic/threads/ThreadColumns", () => ({ ThreadColumns: () => null }));
vi.mock("@/components/agentic/threads/ThreadTerminalDrawer", () => ({ ThreadTerminalDrawer: () => null }));
vi.mock("@/components/agentic/WorkspaceTerminalGrid", async () => ({
  // Memoised like the real grid: a render here is a render every pane would pay for.
  WorkspaceTerminalGrid: (await import("react")).memo(({ session, disabled, active }: { session: { id: string }; disabled?: boolean; active?: boolean }) => {
    renders.set(session.id, (renders.get(session.id) ?? 0) + 1);
    return <div data-testid={`live-grid-${session.id}`} data-disabled={String(Boolean(disabled))} data-active={String(Boolean(active))}>{session.id}</div>;
  }),
}));

const PANES: Record<string, number> = { A: 2, B: 3, C: 4 };
const card = (id: string, open: boolean, front: string) => ({ id, project_id: "p1", folder: "/code/app", name: `Space ${id}`, branch: null,
  terminals: PANES[id], live_terminals: open ? PANES[id] : 0, focus_mode: false, created_at: 0, last_active_at: id === front ? 2 : 1,
  active: id === front });
function stateFor(front: string, open: string[] = ["A", "B"]) {
  return {
    active: true, active_id: front, max_terminals: 64,
    workspaces: open.map((id) => card(id, true, front)),
    session: { id: front, project_id: "p1", folder: "/code/app", name: `Space ${front}`, created_at: 0, focus_mode: false, project: { name: "App" },
      terminals: Array.from({ length: PANES[front] }, (_, i) => ({ key: `k${i}`, history_id: `${front}-${i}`, name: `T${i + 1}`, agent: "codex", display_name: "Codex" })) },
  };
}
function listing(front: string, open: string[] = ["A", "B"]) {
  return { active_project_id: "p1", active_workspace_id: front, projects: [{ id: "p1", path: "/code/app", name: "App", archived: false, scratch: false,
    workspaces: ["A", "B", "C"].map((id) => ({ ...card(id, open.includes(id), front), status: open.includes(id) ? "open" : "closed", restorable: true })) }] };
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}
/** On stage: mounted, not inside a hidden wrapper, and live. */
function onStage(id: string): boolean {
  const grid = screen.queryByTestId(`live-grid-${id}`);
  return Boolean(grid && !grid.closest("[hidden]") && grid.dataset.active === "true");
}
const reads = () => ({ state: api.fetchIdeState.mock.calls.length, projects: api.fetchIdeProjects.mock.calls.length });
const store = () => useIdeProjectsStore.getState();

beforeEach(() => {
  vi.clearAllMocks();
  renders.clear();
  useIdeThreadsStore.setState({ layout: "grid" });
  useIdeProjectsStore.setState({ projects: [], loaded: false, activeWorkspaceId: null, pendingWorkspaceId: null, refreshRequest: null, action: null });
  api.fetchIdeState.mockResolvedValue(stateFor("A"));
  api.fetchIdeProjects.mockResolvedValue(listing("A"));
  api.fetchIdeAgents.mockResolvedValue({ terminal_available: true, max_terminals: 64, agents: [] });
});
afterEach(cleanup);

/** Show B once, so this window knows its panes, then come back to A. */
async function visitB() {
  api.activateWorkspace.mockResolvedValueOnce(stateFor("B"));
  act(() => store().activateWorkspace("B"));
  await waitFor(() => expect(onStage("B")).toBe(true));
  api.activateWorkspace.mockResolvedValueOnce(stateFor("A"));
  act(() => store().activateWorkspace("A"));
  await waitFor(() => expect(store().pendingWorkspaceId).toBeNull());
  await waitFor(() => expect(onStage("A")).toBe(true));
}

describe("switching workspaces never waits for the server", () => {
  it("shows a workspace it has shown before in the same frame, and the server's matching answer re-renders no pane", async () => {
    render(<AgenticIdeView />);
    await waitFor(() => expect(onStage("A")).toBe(true));
    await visitB();
    const answer = deferred<ReturnType<typeof stateFor>>();
    api.activateWorkspace.mockImplementationOnce(() => answer.promise);
    const before = reads();

    act(() => store().activateWorkspace("B"));
    // On stage before the server said anything, and the sidebar agrees.
    expect(onStage("B")).toBe(true);
    expect(onStage("A")).toBe(false);
    expect(store().activeWorkspaceId).toBe("B");
    expect(store().pendingWorkspaceId).toBeNull();
    expect(api.activateWorkspace).toHaveBeenLastCalledWith("B");
    const paneRenders = renders.get("B");

    await act(async () => answer.resolve(stateFor("B")));
    expect(onStage("B")).toBe(true);
    expect(renders.get("B")).toBe(paneRenders);
    // The answer carried the whole state: nothing was read again.
    expect(reads()).toEqual(before);
    // Only the confirmed front reports the prompt target; the server refuses any other.
    expect(api.syncAgenticIdeSurface).toHaveBeenLastCalledWith(expect.objectContaining({ workspaceId: "B" }));
  });

  it("puts a closed workspace's skeleton on stage at once and opens it from the restore's own answer", async () => {
    render(<AgenticIdeView />);
    await waitFor(() => expect(onStage("A")).toBe(true));
    await waitFor(() => expect(store().projects).toHaveLength(1));
    const answer = deferred<ReturnType<typeof stateFor>>();
    api.restoreIdeWorkspace.mockImplementationOnce(() => answer.promise);
    // A second read of the list would never come back: the switch must not need one.
    api.fetchIdeProjects.mockImplementation(() => new Promise(() => {}));
    const before = reads();

    act(() => store().activateWorkspace("C"));
    const skeleton = screen.getByTestId("workspace-grid-skeleton");
    expect(skeleton.dataset.workspaceId).toBe("C");
    expect(skeleton.children).toHaveLength(PANES.C);
    expect(onStage("A")).toBe(false);
    expect(store().pendingWorkspaceId).toBe("C");
    expect(api.restoreIdeWorkspace).toHaveBeenCalledWith("C");

    await act(async () => answer.resolve(stateFor("C", ["A", "B", "C"])));
    expect(onStage("C")).toBe(true);
    // Live and usable at once: the switch never held the view busy.
    expect(screen.getByTestId("live-grid-C").dataset.disabled).toBe("false");
    expect(screen.queryByTestId("workspace-grid-skeleton")).toBeNull();
    expect(store().pendingWorkspaceId).toBeNull();
    expect(store().activeWorkspaceId).toBe("C");
    expect(store().projects[0].workspaces.find((workspace) => workspace.id === "C")?.status).toBe("open");
    expect(reads()).toEqual(before);
  });

  it("never paints a superseded click while the server catches up", async () => {
    render(<AgenticIdeView />);
    await waitFor(() => expect(onStage("A")).toBe(true));
    await visitB();
    const toB = deferred<ReturnType<typeof stateFor>>();
    const toA = deferred<ReturnType<typeof stateFor>>();
    api.activateWorkspace.mockImplementationOnce(() => toB.promise).mockImplementationOnce(() => toA.promise);

    act(() => store().activateWorkspace("B"));
    expect(onStage("B")).toBe(true);
    act(() => store().activateWorkspace("A"));
    expect(onStage("A")).toBe(true);
    // The clicks reach the server in order, one at a time.
    expect(api.activateWorkspace).toHaveBeenLastCalledWith("B");

    await act(async () => toB.resolve(stateFor("B")));
    expect(onStage("A")).toBe(true);
    expect(store().activeWorkspaceId).toBe("A");
    await waitFor(() => expect(api.activateWorkspace).toHaveBeenLastCalledWith("A"));
    await act(async () => toA.resolve(stateFor("A")));
    expect(onStage("A")).toBe(true);
    expect(store().activeWorkspaceId).toBe("A");
    expect(store().pendingWorkspaceId).toBeNull();
  });

  it("a click that brings the view on screen switches without first reading the grid it replaces", async () => {
    // The app tells the view it is on screen from a store, as the sidebar's
    // click changes the section and asks for the workspace in one update.
    const section = create<{ onScreen: boolean }>(() => ({ onScreen: false }));
    function Host() {
      return <AgenticIdeView onScreen={section((value) => value.onScreen)} />;
    }
    render(<Host />);
    await screen.findByTestId("live-grid-A");
    await waitFor(() => expect(store().projects).toHaveLength(1));
    api.activateWorkspace.mockResolvedValueOnce(stateFor("B"));
    const before = reads();

    act(() => {
      section.setState({ onScreen: true });
      store().activateWorkspace("B");
    });
    await waitFor(() => expect(onStage("B")).toBe(true));
    expect(reads()).toEqual(before);
  });
});
