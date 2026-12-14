import { StrictMode } from "react";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { resetWindowActivityForTests } from "@/lib/windowActivity";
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
const threadLifecycle = vi.hoisted(() => ({ mounts: 0, unmounts: 0 }));

vi.mock("@/lib/agenticIdeApi", () => api);
vi.mock("@/lib/ideViewApi", () => ({ reportIdeView: vi.fn(() => Promise.resolve()) }));
vi.mock("@/lib/chatLibraryApi", () => ({ openProject: vi.fn() }));
vi.mock("@/store/events", () => ({
  useEventStore: Object.assign(
    (select: (value: unknown) => unknown) => select({ pushToast: api.pushToast }),
    { getState: () => ({ pushToast: api.pushToast }) },
  ),
}));
vi.mock("@/components/agentic/FolderPicker", () => ({ FolderPicker: () => null }));
vi.mock("@/components/agentic/VoiceBubble", () => ({
  VoiceBubble: () => null,
  storedVoiceBubbleOpen: () => false,
  storeVoiceBubbleOpen: vi.fn(),
}));
vi.mock("@/components/agentic/threads/ThreadTerminalDrawer", () => ({
  ThreadTerminalDrawer: () => null,
}));
vi.mock("@/components/agentic/threads/ThreadColumns", async () => {
  const { useEffect } = await import("react");
  return {
    ThreadColumns: ({ onScreen }: { onScreen: boolean }) => {
      useEffect(() => {
        threadLifecycle.mounts += 1;
        return () => {
          threadLifecycle.unmounts += 1;
        };
      }, []);
      return <div data-testid="mock-thread-columns" data-on-screen={String(onScreen)} />;
    },
  };
});
vi.mock("@/components/agentic/WorkspaceTerminalGrid", () => ({
  WorkspaceTerminalGrid: ({ session, disabled }: { session: { id: string }; disabled?: boolean }) => (
    <div data-testid={`live-grid-${session.id}`} data-disabled={String(Boolean(disabled))}>
      {session.id}
    </div>
  ),
}));

function stateFor(id: string) {
  return {
    active: true,
    active_id: id,
    max_terminals: 8,
    workspaces: [
      { id: "A", name: "A", folder: "/code/app", active: id === "A" },
      { id: "B", name: "B", folder: "/code/app", active: id === "B" },
    ],
    session: {
      id,
      project_id: "p1",
      folder: "/code/app",
      name: id,
      created_at: 0,
      focus_mode: false,
      project: { name: "App" },
      terminals: [],
    },
  };
}

const project = {
  id: "p1",
  path: "/code/app",
  name: "App",
  archived: false,
  scratch: false,
  workspaces: ["A", "B"].map((id) => ({
    id,
    name: id,
    project_id: "p1",
    folder: "/code/app",
    status: "open",
  })),
};

beforeEach(() => {
  vi.clearAllMocks();
  threadLifecycle.mounts = 0;
  threadLifecycle.unmounts = 0;
  useIdeThreadsStore.setState({ layout: "threads" });
  useIdeProjectsStore.setState({
    projects: [],
    activeWorkspaceId: null,
    pendingWorkspaceId: null,
    refreshRequest: null,
    action: null,
  });
  api.fetchIdeState.mockResolvedValue(stateFor("A"));
  api.fetchIdeProjects.mockResolvedValue({
    projects: [project],
    active_project_id: "p1",
    active_workspace_id: "A",
    max_terminals: 8,
  });
  api.fetchIdeAgents.mockResolvedValue({ terminal_available: true, max_terminals: 8, agents: [] });
});

afterEach(() => {
  cleanup();
  resetWindowActivityForTests();
  vi.useRealTimers();
});

describe("AgenticIdeView switch smoothness", () => {
  it("publishes a slow first read without another click and never overlaps polling pairs", async () => {
    vi.useFakeTimers();
    useIdeThreadsStore.setState({ layout: "grid" });
    const listing = (id: string) => ({ projects: [project], active_workspace_id: id });
    api.fetchIdeState.mockImplementationOnce(() => new Promise((resolve) => {
      setTimeout(() => resolve(stateFor("A")), 4500);
    })).mockResolvedValue(stateFor("B"));
    api.fetchIdeProjects.mockResolvedValueOnce(listing("A")).mockResolvedValue(listing("B"));
    render(<StrictMode><AgenticIdeView /></StrictMode>);
    await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
    expect(api.fetchIdeAgents).toHaveBeenCalledTimes(1);
    expect(api.fetchIdeState).toHaveBeenCalledTimes(1);
    expect(api.fetchIdeProjects).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(500); });
    expect(useIdeProjectsStore.getState().activeWorkspaceId).toBe("A");
    await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
    expect(useIdeProjectsStore.getState().activeWorkspaceId).toBe("B");
    expect(api.fetchIdeState).toHaveBeenCalledTimes(2);
    expect(api.fetchIdeProjects).toHaveBeenCalledTimes(2);
  });

  it("stops polling off screen and refreshes once on return", async () => {
    vi.useFakeTimers();
    const view = render(<AgenticIdeView />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(useIdeProjectsStore.getState().activeWorkspaceId).toBe("A");
    view.rerender(<AgenticIdeView onScreen={false} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(12_000); });
    expect(api.fetchIdeState).toHaveBeenCalledTimes(1);
    api.fetchIdeState.mockResolvedValue(stateFor("B"));
    api.fetchIdeProjects.mockResolvedValue({ projects: [project], active_workspace_id: "B" });
    view.rerender(<AgenticIdeView />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(useIdeProjectsStore.getState().activeWorkspaceId).toBe("B");
    expect(api.fetchIdeState).toHaveBeenCalledTimes(2);
    expect(api.fetchIdeProjects).toHaveBeenCalledTimes(2);
  });

  it("updates an unfocused visible grid without input, pauses when hidden and reads on restore", async () => {
    vi.useFakeTimers();
    useIdeThreadsStore.setState({ layout: "grid" });
    await act(async () => { render(<AgenticIdeView />); });
    await act(async () => { await vi.dynamicImportSettled(); });
    window.dispatchEvent(new Event("blur"));
    api.fetchIdeState.mockResolvedValue(stateFor("B"));
    api.fetchIdeProjects.mockResolvedValue({ projects: [project], active_workspace_id: "B" });
    await act(async () => { await vi.advanceTimersByTimeAsync(4100); });
    expect(api.fetchIdeState).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId("live-grid-B").closest("[hidden]")).toBeNull();
    window.dispatchEvent(new Event("pagehide"));
    await act(async () => { await vi.advanceTimersByTimeAsync(12_000); });
    expect(api.fetchIdeState).toHaveBeenCalledTimes(2);
    await act(async () => { window.dispatchEvent(new Event("pageshow")); });
    expect(api.fetchIdeState).toHaveBeenCalledTimes(3);
    expect(api.fetchIdeProjects).toHaveBeenCalledTimes(3);
  });

  it("does not wait for a hidden window's obsolete read to finish on restore", async () => {
    vi.useFakeTimers();
    let resolve!: (value: ReturnType<typeof stateFor>) => void;
    api.fetchIdeState.mockImplementationOnce(() => new Promise((done) => { resolve = done; }));
    await act(async () => { render(<AgenticIdeView />); });
    window.dispatchEvent(new Event("pagehide"));
    expect(api.fetchIdeState.mock.calls[0][0].aborted).toBe(true);
    api.fetchIdeState.mockResolvedValue(stateFor("B"));
    api.fetchIdeProjects.mockResolvedValue({ projects: [project], active_workspace_id: "B" });
    await act(async () => { window.dispatchEvent(new Event("pageshow")); });
    expect(useIdeProjectsStore.getState().activeWorkspaceId).toBe("B");
    await act(async () => { resolve(stateFor("A")); });
    expect(useIdeProjectsStore.getState().activeWorkspaceId).toBe("B");
    expect(api.fetchIdeState).toHaveBeenCalledTimes(2);
    expect(api.pushToast).not.toHaveBeenCalled();
  });

  it("cancels a superseded read and ignores its late result after navigation", async () => {
    vi.useFakeTimers();
    useIdeThreadsStore.setState({ layout: "grid" });
    await act(async () => { render(<AgenticIdeView />); });
    let resolve!: (value: ReturnType<typeof stateFor>) => void;
    api.fetchIdeState.mockImplementationOnce(() => new Promise((done) => { resolve = done; }));
    await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
    const signal = api.fetchIdeState.mock.calls[1][0] as AbortSignal;
    expect(signal.aborted).toBe(false);
    expect(api.fetchIdeProjects.mock.calls[1][0]).toBe(signal);
    api.activateWorkspace.mockResolvedValue(stateFor("B"));
    api.fetchIdeProjects.mockResolvedValue({ projects: [project], active_workspace_id: "B" });
    await act(async () => { useIdeProjectsStore.getState().activateWorkspace("B"); });
    expect(signal.aborted).toBe(true);
    await act(async () => { resolve(stateFor("A")); });
    expect(useIdeProjectsStore.getState().activeWorkspaceId).toBe("B");
    // A real backend change back to A must still publish, despite the old cached A snapshot.
    api.fetchIdeProjects.mockResolvedValue({ projects: [project], active_workspace_id: "A" });
    await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
    expect(useIdeProjectsStore.getState().activeWorkspaceId).toBe("A");
    expect(api.pushToast).not.toHaveBeenCalled();
  });

  it("keeps ThreadColumns mounted across Chat <-> Grid switches and toggles onScreen", async () => {
    render(<AgenticIdeView onScreen />);
    const columns = await screen.findByTestId("mock-thread-columns");
    expect(columns.dataset.onScreen).toBe("true");
    // The node can appear before React runs its passive mount effect.
    await waitFor(() => expect(threadLifecycle).toEqual({ mounts: 1, unmounts: 0 }));

    act(() => useIdeThreadsStore.getState().setLayout("grid"));
    expect(screen.getByTestId("mock-thread-columns")).toBe(columns);
    expect(columns.dataset.onScreen).toBe("false");
    expect(threadLifecycle).toEqual({ mounts: 1, unmounts: 0 });

    act(() => useIdeThreadsStore.getState().setLayout("threads"));
    expect(screen.getByTestId("mock-thread-columns")).toBe(columns);
    expect(columns.dataset.onScreen).toBe("true");
    expect(threadLifecycle).toEqual({ mounts: 1, unmounts: 0 });
  });

  it("switches open workspaces without re-fetching IdeState or disabling the live grid", async () => {
    useIdeThreadsStore.setState({ layout: "grid" });
    let resolveSwitch!: (value: ReturnType<typeof stateFor>) => void;
    api.activateWorkspace.mockImplementation(
      () => new Promise<ReturnType<typeof stateFor>>((resolve) => { resolveSwitch = resolve; }),
    );

    render(<AgenticIdeView onScreen />);
    const gridA = await screen.findByTestId("live-grid-A");
    expect(gridA.dataset.disabled).toBe("false");
    const stateReadsBefore = api.fetchIdeState.mock.calls.length;

    api.fetchIdeProjects.mockResolvedValue({
      projects: [project],
      active_project_id: "p1",
      active_workspace_id: "B",
      max_terminals: 8,
    });

    act(() => useIdeProjectsStore.getState().activateWorkspace("B"));
    await waitFor(() => expect(api.activateWorkspace).toHaveBeenCalledWith("B"));
    // Switching between open workspaces does not disable the active grid.
    expect(screen.getByTestId("live-grid-A").dataset.disabled).toBe("false");

    await act(async () => {
      resolveSwitch(stateFor("B"));
    });

    const gridB = await screen.findByTestId("live-grid-B");
    expect(gridB.dataset.disabled).toBe("false");
    expect(useIdeProjectsStore.getState().activeWorkspaceId).toBe("B");
    expect(useIdeProjectsStore.getState().pendingWorkspaceId).toBeNull();
    // `activateWorkspace` already returned IdeState — no duplicate fetchIdeState call.
    expect(api.fetchIdeState).toHaveBeenCalledTimes(stateReadsBefore);
  });
});
