import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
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
    loaded: false,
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

afterEach(cleanup);

describe("AgenticIdeView switch smoothness", () => {
  it("opens Chat during a slow grid read and lets that same read finish across polls", async () => {
    let finish!: (value: ReturnType<typeof stateFor>) => void;
    api.fetchIdeState.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    vi.useFakeTimers();
    try {
      render(<AgenticIdeView />);
      await act(() => vi.advanceTimersByTimeAsync(8500));
      const columns = screen.getByTestId("mock-thread-columns");
      expect(useIdeProjectsStore.getState().projects).toEqual([project]);
      expect(api.fetchIdeState).toHaveBeenCalledTimes(1);
      expect(api.fetchIdeProjects).toHaveBeenCalledTimes(1);
      act(() => useIdeThreadsStore.getState().setLayout("grid"));
      expect(screen.getByTestId("agentic-ide-loading")).toBeTruthy();
      await act(async () => finish(stateFor("A")));
      expect(screen.queryByTestId("agentic-ide-loading")).toBeNull();
      expect(screen.getByTestId("mock-thread-columns")).toBe(columns);
    } finally {
      vi.useRealTimers();
    }
    expect(await screen.findByTestId("live-grid-A")).toBeTruthy();
  });

  it("retries a failed first read and never publishes an inconsistent grid pair", async () => {
    useIdeThreadsStore.setState({ layout: "grid" });
    api.fetchIdeState.mockRejectedValueOnce(new Error("still warming")).mockResolvedValueOnce(stateFor("B"));
    render(<AgenticIdeView />);
    await waitFor(() => expect(api.pushToast).toHaveBeenCalledWith("error", "still warming"));
    expect(useIdeProjectsStore.getState().loaded).toBe(false);
    act(() => useIdeProjectsStore.getState().requestRefresh());
    expect(await screen.findByTestId("live-grid-A")).toBeTruthy();
    expect(api.fetchIdeState).toHaveBeenCalledTimes(3);
    expect(useIdeProjectsStore.getState().activeWorkspaceId).toBe("A");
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
    // B is on stage at once, as a skeleton: this window never showed its panes.
    // A stays mounted behind it, parked off stage rather than left on screen.
    expect(screen.getByTestId("workspace-grid-skeleton").dataset.workspaceId).toBe("B");
    expect(screen.getByTestId("live-grid-A").closest("[hidden]")).not.toBeNull();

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
