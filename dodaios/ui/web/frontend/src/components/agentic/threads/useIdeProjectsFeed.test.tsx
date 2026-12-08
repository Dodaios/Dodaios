import { act, cleanup, render } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";
import type { IdeProject } from "@/lib/agenticIdeApi";

const fetchIdeProjects = vi.fn();

let useIdeProjectsStore: typeof import("@/store/ideProjects").useIdeProjectsStore;
let useIdeProjectsFeed: typeof import("./useIdeProjectsFeed").useIdeProjectsFeed;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/lib/agenticIdeApi", async (importOriginal) => ({
    ...(await importOriginal<typeof import("@/lib/agenticIdeApi")>()),
    fetchIdeProjects,
  }));
  ({ useIdeProjectsStore } = await import("@/store/ideProjects"));
  ({ useIdeProjectsFeed } = await import("./useIdeProjectsFeed"));
});

afterAll(() => {
  vi.doUnmock("@/lib/agenticIdeApi");
  vi.resetModules();
});

function Feed() {
  useIdeProjectsFeed();
  return null;
}

const listing = (name: string, active: string | null = null) => ({
  projects: [{ id: "p1", name, path: "/work/app", workspaces: [] } as unknown as IdeProject],
  active_workspace_id: active,
});
const settle = () => act(async () => { await Promise.resolve(); await Promise.resolve(); });

beforeEach(() => {
  vi.useFakeTimers();
  fetchIdeProjects.mockReset().mockResolvedValue(listing("App"));
  useIdeProjectsStore.setState({ projects: [], activeWorkspaceId: null, viewLive: false, refreshRequest: null });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it("reads the projects for the sidebar while no coding view is on screen, and keeps them fresh", async () => {
  render(<Feed />);
  await settle();
  expect(fetchIdeProjects).toHaveBeenCalledTimes(1);
  expect(useIdeProjectsStore.getState().projects.map((project) => project.name)).toEqual(["App"]);

  fetchIdeProjects.mockResolvedValue(listing("App renamed", "w1"));
  await act(async () => { await vi.advanceTimersByTimeAsync(8000); });
  expect(fetchIdeProjects).toHaveBeenCalledTimes(2);
  expect(useIdeProjectsStore.getState().projects[0].name).toBe("App renamed");
  expect(useIdeProjectsStore.getState().activeWorkspaceId).toBe("w1");
});

it("stands down while the coding view reads the list itself, and takes over again when it leaves the screen", async () => {
  useIdeProjectsStore.setState({ viewLive: true });
  render(<Feed />);
  await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
  expect(fetchIdeProjects).not.toHaveBeenCalled();

  act(() => useIdeProjectsStore.getState().setViewLive(false));
  await settle();
  expect(fetchIdeProjects).toHaveBeenCalledTimes(1);
});

it("does not publish a read that the coding view has overtaken", async () => {
  let answer!: (value: ReturnType<typeof listing>) => void;
  fetchIdeProjects.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
  render(<Feed />);
  act(() => {
    useIdeProjectsStore.getState().setViewLive(true);
    useIdeProjectsStore.getState().publish(listing("From the view").projects, "w9");
  });
  await act(async () => { answer(listing("Stale")); await Promise.resolve(); });
  expect(useIdeProjectsStore.getState().projects[0].name).toBe("From the view");
  expect(useIdeProjectsStore.getState().activeWorkspaceId).toBe("w9");
});

it("answers a refresh asked for through the store (a folder renamed or removed from the list)", async () => {
  render(<Feed />);
  await settle();
  fetchIdeProjects.mockResolvedValue(listing("Renamed"));
  act(() => useIdeProjectsStore.getState().requestRefresh());
  await settle();
  expect(fetchIdeProjects).toHaveBeenCalledTimes(2);
  expect(useIdeProjectsStore.getState().projects[0].name).toBe("Renamed");
});

it("says so in the log when a read fails and keeps the list it had", async () => {
  render(<Feed />);
  await settle();
  const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
  fetchIdeProjects.mockRejectedValue(new Error("backend restarting"));
  await act(async () => { await vi.advanceTimersByTimeAsync(8000); });
  expect(warn).toHaveBeenCalledWith("Project list refresh failed:", expect.any(Error));
  expect(useIdeProjectsStore.getState().projects.map((project) => project.name)).toEqual(["App"]);
});
