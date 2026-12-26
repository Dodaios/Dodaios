import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AgenticIdeView } from "./AgenticIdeView";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { VIEW_INVALIDATED_EVENT } from "@/lib/socketAwarePoll";

/**
 * The Agentic IDE view with a live socket (ADR-0049, item 7): no 4 s poll, but
 * a pane's recap that changes on the backend is on screen within the sweep's
 * 2 s plus one coalesced notice, and a notice that lands while a read is
 * already under way is followed by exactly one more read.
 */

const api = vi.hoisted(() => ({
  fetchIdeState: vi.fn(), fetchIdeProjects: vi.fn(), fetchIdeAgents: vi.fn(),
  startIdeSession: vi.fn(), activateWorkspace: vi.fn(), restoreIdeWorkspace: vi.fn(),
  addTerminal: vi.fn(), closeTerminal: vi.fn(), closeWorkspace: vi.fn(), renameWorkspace: vi.fn(), reorderIdeTerminals: vi.fn(),
  syncAgenticIdeSurface: vi.fn(() => Promise.resolve()), pushToast: vi.fn(),
}));
vi.mock("@/lib/agenticIdeApi", () => api);
vi.mock("@/lib/ideViewApi", () => ({ reportIdeView: vi.fn(() => Promise.resolve()) }));
vi.mock("@/lib/chatLibraryApi", () => ({ openProject: vi.fn() }));
vi.mock("@/store/events", () => {
  const state = { pushToast: api.pushToast, connected: true };
  return { useEventStore: Object.assign((select: (value: unknown) => unknown) => select(state), { getState: () => state }) };
});
vi.mock("@/components/agentic/VoiceBubble", () => ({ VoiceBubble: () => null, storedVoiceBubbleOpen: () => false, storeVoiceBubbleOpen: vi.fn() }));
vi.mock("@/components/agentic/WorkspaceTerminalGrid", () => ({
  WorkspaceTerminalGrid: ({ session }: { session: { terminals: { name: string; recap: string }[] } }) => (
    <div data-testid="recaps">{session.terminals.map((terminal) => `${terminal.name}: ${terminal.recap}`).join("; ")}</div>
  ),
}));

const project = { id: "p1", path: "/code/app", name: "App", color: null, pinned: false, archived: false,
  created_at: 0, last_opened_at: 0, exists: true, chats: 0, scratch: false, workspaces: [] };
const stateWith = (recap: string) => ({
  active: true, max_terminals: 8, workspaces: [], active_id: "w1",
  session: { id: "w1", project_id: "p1", folder: "/code/app", name: "App work", created_at: 0, focus_mode: false,
    project: { name: "App" }, terminals: [{ key: "t1", name: "T1", agent: "codex", status: "live", recap }] },
});
const notice = () => window.dispatchEvent(new CustomEvent(VIEW_INVALIDATED_EVENT, { detail: { topic: "ide_state", key: "" } }));

beforeEach(() => {
  vi.clearAllMocks();
  useIdeThreadsStore.setState({ layout: "grid" });
  useIdeProjectsStore.setState({ projects: [], activeWorkspaceId: null, pendingWorkspaceId: null, refreshRequest: null, action: null });
  api.fetchIdeProjects.mockResolvedValue({ projects: [project], active_workspace_id: "w1" });
  api.fetchIdeAgents.mockResolvedValue({ terminal_available: true, max_terminals: 8, suggested_names: [], agents: [] });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("shows a recap that changed on the backend within a notice, without the 4 s poll", async () => {
  api.fetchIdeState.mockResolvedValue(stateWith("Reading the tests"));
  render(<AgenticIdeView />);
  expect((await screen.findByTestId("recaps")).textContent).toBe("T1: Reading the tests");
  const reads = api.fetchIdeState.mock.calls.length;

  // Ten seconds with the socket live and nothing said: no read at all.
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
  vi.useFakeTimers();
  await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
  expect(api.fetchIdeState).toHaveBeenCalledTimes(reads);

  // The sweep saw the recap change and the backend said so.
  api.fetchIdeState.mockResolvedValue(stateWith("Fixing the login test"));
  const said = Date.now();
  act(() => notice());
  await act(async () => { await vi.advanceTimersByTimeAsync(300); });
  vi.useRealTimers();
  await waitFor(() => expect(screen.getByTestId("recaps").textContent).toBe("T1: Fixing the login test"));
  expect(Date.now() - said).toBeLessThan(2_000);
});

it("reads exactly once more when a notice arrives while a read is under way", async () => {
  api.fetchIdeState.mockResolvedValue(stateWith("Old"));
  render(<AgenticIdeView />);
  await screen.findByTestId("recaps");
  await waitFor(() => expect(api.fetchIdeState).toHaveBeenCalled());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });

  // A slow read is under way (a requested refresh, the backend busy) ...
  let finish!: (value: unknown) => void;
  api.fetchIdeState.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
  act(() => useIdeProjectsStore.getState().requestRefresh());
  await waitFor(() => expect(finish).toBeTypeOf("function"));
  const before = api.fetchIdeState.mock.calls.length;

  // ... when two notices say the grid changed: the poll stands down for it.
  api.fetchIdeState.mockResolvedValue(stateWith("New"));
  act(() => { notice(); notice(); });
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 400)); });
  expect(api.fetchIdeState).toHaveBeenCalledTimes(before);

  // That read predates the change, so one more read follows it, and only one.
  await act(async () => { finish(stateWith("Old")); });
  await waitFor(() => expect(screen.getByTestId("recaps").textContent).toBe("T1: New"));
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 400)); });
  expect(api.fetchIdeState).toHaveBeenCalledTimes(before + 1);
});

it("reads after a workspace switch when a notice arrived while the switch was running", async () => {
  const two = { ...stateWith("Old"), workspaces: [{ id: "w1" }, { id: "w2" }] };
  api.fetchIdeState.mockResolvedValue(two);
  api.fetchIdeProjects.mockResolvedValue({
    projects: [{ ...project, workspaces: [
      { id: "w1", project_id: "p1", folder: "/code/app", name: "One", status: "open", active: true },
      { id: "w2", project_id: "p1", folder: "/code/app", name: "Two", status: "open", active: false },
    ] }],
    active_workspace_id: "w1",
  });
  render(<AgenticIdeView />);
  await screen.findByTestId("recaps");
  await waitFor(() => expect(useIdeProjectsStore.getState().loaded).toBe(true));
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });

  let switched!: (value: unknown) => void;
  api.activateWorkspace.mockImplementationOnce(() => new Promise((resolve) => { switched = resolve; }));
  act(() => useIdeProjectsStore.getState().activateWorkspace("w2"));
  await waitFor(() => expect(switched).toBeTypeOf("function"));
  const before = api.fetchIdeState.mock.calls.length;

  // The backend says the grid changed while the switch is still running: the
  // view does not read now (the switch owns the grid) ...
  act(() => notice());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 400)); });
  expect(api.fetchIdeState).toHaveBeenCalledTimes(before);

  // ... but owes the read, and makes it once the switch is done.
  const after = { ...stateWith("New"), active_id: "w2", session: { ...stateWith("New").session, id: "w2" } };
  api.fetchIdeState.mockResolvedValue(after);
  api.fetchIdeProjects.mockResolvedValue({ projects: [project], active_workspace_id: "w2" });
  await act(async () => { switched(after); });
  await waitFor(() => expect(api.fetchIdeState.mock.calls.length).toBeGreaterThan(before));
});
