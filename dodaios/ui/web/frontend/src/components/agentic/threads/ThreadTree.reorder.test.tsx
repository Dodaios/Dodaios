import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { AgentChatSession } from "@/lib/agentChatApi";
import type { IdeProject } from "@/lib/agenticIdeApi";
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
  useIdeProjectsStore.setState({ projects: [project("p1"), project("p2")], activeWorkspaceId: null });
  useIdeThreadsStore.setState({
    layout: "threads", selection: { projectId: "p1", sessionId: null },
    projectOf: {}, seen: {}, archived: {}, threadOrder: {}, split: [],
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

  act(() => useThreadChatStore.setState({
    sessions: [session("new", 0), session("first", -1), session("second", 1), session("third", 2)],
  }));
  expect(rows()).toEqual(["new", "second", "third", "first"]);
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
  fireEvent.keyDown(screen.getByRole("button", { name: "third" }), { altKey: true, key: "ArrowUp" });
  expect(rows()).toEqual(["first", "third", "second"]);
  fireEvent.contextMenu(screen.getByTestId("thread-row-third"));
  fireEvent.click(screen.getByRole("menuitem", { name: "Move up" }));
  expect(rows()).toEqual(["third", "first", "second"]);
  fireEvent.contextMenu(screen.getByTestId("thread-row-third"));
  fireEvent.click(screen.getByRole("menuitem", { name: "Sort project by recent activity" }));
  expect(rows()).toEqual(["first", "second", "third"]);
  expect(screen.getAllByTestId("thread-day-line")).toHaveLength(2);
});
