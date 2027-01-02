import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { AgentChatSession } from "@/lib/agentChatApi";
import type { IdeProject } from "@/lib/agenticIdeApi";
import { useEventStore } from "@/store/events";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { ThreadTree } from "./ThreadTree";
import { THREAD_DRAG_MIME, THREAD_PROJECT_DRAG_MIME, draggedThread, useThreadChatStore } from "./threadModel";

vi.mock("@/lib/teamThreadsApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/teamThreadsApi")>()),
  useTeamThreads: () => ({ data: [] }),
}));
vi.mock("../useSessionGitHub", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../useSessionGitHub")>()),
  useThreadGitHub: () => ({ status: null, pending: false }),
}));

const ORDER_KEY = "jarvis.agenticIde.threadOrder.v1";
const DAY = 86_400_000;
const now = new Date().setHours(12, 0, 0, 0);

const project = (id: string) => ({
  id, name: id, path: `/${id}`, color: null, pinned: false, archived: false, scratch: false,
  created_at: 0, last_opened_at: 0, exists: true, chats: 0, workspaces: [],
}) as IdeProject;

const session = (id: string, age: number, projectId = "p1") => ({
  session_id: id, title: id, cwd: `/${projectId}`, updated_ms: now - age * DAY, provider: "",
}) as AgentChatSession;

const rows = (projectId = "p1") =>
  within(screen.getByTestId(`thread-project-${projectId}`)).getAllByTestId(/^thread-row-/)
    .map((row) => row.getAttribute("data-testid")?.slice("thread-row-".length));

function drag(source: string, target: string, before: boolean) {
  const data = new Map<string, string>();
  const transfer = {
    types: [THREAD_DRAG_MIME, THREAD_PROJECT_DRAG_MIME],
    effectAllowed: "",
    dropEffect: "",
    setData: (type: string, value: string) => void data.set(type, value),
    getData: (type: string) => data.get(type) ?? "",
  };
  const from = screen.getByTestId(`thread-row-${source}`);
  const to = screen.getByTestId(`thread-row-${target}`);
  vi.spyOn(to, "getBoundingClientRect").mockReturnValue({ top: 0, height: 32 } as DOMRect);
  fireEvent.dragStart(from, { dataTransfer: transfer });
  expect(transfer.getData(THREAD_DRAG_MIME)).toBe(source);
  expect(transfer.effectAllowed).toBe("copyMove");
  const event = (type: string) => Object.assign(
    new MouseEvent(type, { bubbles: true, cancelable: true, clientY: before ? 4 : 28 }),
    { dataTransfer: transfer },
  );
  const accepted = !fireEvent(to, event("dragover"));
  fireEvent(to, event("drop"));
  fireEvent.dragEnd(from, { dataTransfer: transfer });
  return accepted;
}

beforeEach(() => {
  localStorage.clear();
  // These are about a project's own rows: its folder is open, the thread view is on screen,
  // and the store holds the projects (the list reads them itself only while no view does).
  localStorage.setItem("jarvis.ide.threadExpansion.v2", JSON.stringify({ p1: true, p2: true, p3: true }));
  useEventStore.setState({ activeSection: "agentic-ide" });
  useIdeProjectsStore.setState({ projects: [project("p1"), project("p2")], activeWorkspaceId: null, viewLive: true });
  useIdeThreadsStore.setState({
    layout: "threads", selection: { projectId: "p1", sessionId: null },
    projectOf: {}, seen: {}, archived: {}, threadOrder: {}, threadOrderAt: {}, split: [],
  });
  useThreadChatStore.setState({
    sessions: [session("first", 0), session("second", 1), session("third", 2), session("other", 0, "p2")],
    loadCatalog: vi.fn().mockResolvedValue(undefined), loadSessions: vi.fn().mockResolvedValue(undefined),
  });
});

afterEach(cleanup);

it("drops chats before or after each other across dates and persists the resulting order", () => {
  render(<ThreadTree />);
  expect(rows()).toEqual(["first", "second", "third"]);
  expect(screen.getAllByTestId("thread-day-line")).toHaveLength(2);

  expect(drag("third", "first", true)).toBe(true);
  expect(rows()).toEqual(["third", "first", "second"]);
  expect(drag("third", "second", false)).toBe(true);
  expect(rows()).toEqual(["first", "second", "third"]);
  expect(drag("first", "third", false)).toBe(true);
  expect(rows()).toEqual(["second", "third", "first"]);
  expect(draggedThread()).toBeNull();
  expect(screen.queryByTestId("thread-day-line")).toBeNull();
  expect(JSON.parse(localStorage.getItem(ORDER_KEY) ?? "{}")).toEqual({ p1: ["second", "third", "first"] });

  // A thread prompted after the manual reorder jumps straight to the top, even if it was placed at the bottom before.
  act(() => useThreadChatStore.setState({
    sessions: [session("new", 0), session("first", -1), session("second", 1), session("third", 2)],
  }));
  // Four threads fold at three until "Show more" opens the next stage.
  expect(rows()).toEqual(["first", "new", "second"]);
  fireEvent.click(within(screen.getByTestId("thread-project-p1")).getByText("Show 1 more"));
  expect(rows()).toEqual(["first", "new", "second", "third"]);

  // A newer prompt on another thread moves that one to #1, keeping the previous one right below it.
  act(() => useThreadChatStore.setState({
    sessions: [session("new", -2), session("first", -1), session("second", 1), session("third", 2)],
  }));
  expect(rows()).toEqual(["new", "first", "second", "third"]);
});

it("leaves no-op drops and drops across projects alone", () => {
  render(<ThreadTree />);
  expect(drag("first", "other", true)).toBe(false);
  expect(drag("first", "second", true)).toBe(true);
  expect(rows()).toEqual(["first", "second", "third"]);
  expect(rows("p2")).toEqual(["other"]);
  expect(localStorage.getItem(ORDER_KEY)).toBeNull();
});

it("moves a focused chat and restores activity order from the row menu", () => {
  render(<ThreadTree />);
  // A thread takes a new place among its project's own rows; its row under "Recent" keeps the order of activity.
  fireEvent.keyDown(within(screen.getByTestId("thread-project-p1")).getByRole("button", { name: "third" }), { altKey: true, key: "ArrowUp" });
  expect(rows()).toEqual(["first", "third", "second"]);
  fireEvent.contextMenu(screen.getByTestId("thread-row-third"));
  fireEvent.click(screen.getByRole("menuitem", { name: "Move up" }));
  expect(rows()).toEqual(["third", "first", "second"]);
  fireEvent.contextMenu(screen.getByTestId("thread-row-third"));
  fireEvent.click(screen.getByRole("menuitem", { name: "Sort project by recent activity" }));
  expect(rows()).toEqual(["first", "second", "third"]);
  expect(screen.getAllByTestId("thread-day-line")).toHaveLength(2);
});
