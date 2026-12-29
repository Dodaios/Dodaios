import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { AgentChatSession } from "@/lib/agentChatApi";
import type { IdeProject } from "@/lib/agenticIdeApi";
import type { ThreadGroup } from "@/lib/threadGroupsApi";
import { useEventStore } from "@/store/events";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useThreadGroupsStore } from "@/store/threadGroups";
import { ThreadTree } from "./ThreadTree";
import { foldInSidebar } from "./sidebarFold";
import { firstEmoji } from "./ThreadGroupLook";
import { useThreadChatStore } from "./threadModel";

vi.mock("@/lib/teamThreadsApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/teamThreadsApi")>()),
  useTeamThreads: () => ({ data: [] }),
}));
vi.mock("../useSessionGitHub", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../useSessionGitHub")>()),
  useThreadGitHub: () => ({ status: null, pending: false }),
}));

const NOW = Date.now();
const project = (id: string) => ({
  id, name: id, path: `/${id}`, color: null, pinned: false, archived: false, scratch: false,
  created_at: 0, last_opened_at: 0, exists: true, chats: 0, workspaces: [],
}) as IdeProject;
const session = (id: string, minutes: number, projectId = "p1", more: Partial<AgentChatSession> = {}) => ({
  session_id: id, title: id, cwd: `/${projectId}`, updated_ms: NOW - minutes * 60_000, provider: "", ...more,
}) as AgentChatSession;
const group = (id: string, name: string, sessionIds: string[], projectId = "p1"): ThreadGroup => ({
  group_id: id, project_id: projectId, name, color: "", icon: "", position: 0, created_ms: 0, session_ids: sessionIds,
});

/** The backend: what it holds, and what it was asked to change. */
let stored: ThreadGroup[] = [];
let sent: { method: string; path: string; body: unknown }[] = [];
let refuse: { status: number; detail: string } | null = null;

const answer = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function backend(input: RequestInfo | URL, init?: RequestInit): Response {
  const path = String(input);
  if (!path.startsWith("/api/agent-chat/thread-groups")) return answer({ detail: "not here" }, 404);
  const method = init?.method ?? "GET";
  if (method === "GET") return answer({ groups: stored });
  const body = init?.body ? JSON.parse(String(init.body)) as Record<string, never> : undefined;
  const rest = path.slice("/api/agent-chat/thread-groups".length);
  sent.push({ method, path: rest, body });
  if (refuse) return answer({ detail: refuse.detail }, refuse.status);
  const [, id, chats, remove] = rest.split("/");
  const ids = (body as { session_ids?: string[] } | undefined)?.session_ids ?? [];
  if (!id) stored = [...stored, { ...group("grp_new", (body as unknown as { name: string }).name, ids) }];
  else if (id === "order") {
    const order = (body as unknown as { group_ids: string[] }).group_ids;
    stored = order.map((one) => stored.find((entry) => entry.group_id === one)!);
  } else if (method === "DELETE") stored = stored.filter((entry) => entry.group_id !== id);
  else if (chats) stored = stored.map((entry) => ({ ...entry, session_ids: [
    ...entry.session_ids.filter((one) => !ids.includes(one)), ...(entry.group_id === id && !remove ? ids : [])] }));
  else stored = stored.map((entry) => entry.group_id === id ? { ...entry, ...body } : entry);
  return answer(stored.at(-1) ?? {});
}

const rowsIn = (testId: string) => within(screen.getByTestId(testId)).queryAllByTestId(/^thread-row-/)
  .map((row) => row.getAttribute("data-testid")?.slice("thread-row-".length));
const headings = () => screen.queryAllByTestId(/^thread-group-header-/).map((node) => node.getAttribute("data-testid")?.slice("thread-group-header-".length));
const headingButton = (id: string) => within(screen.getByTestId(`thread-group-header-${id}`)).getAllByRole("button")[0];

function drag(fromId: string, toId: string, upper = true) {
  const data = new Map<string, string>();
  const transfer = {
    get types() { return [...data.keys()]; }, effectAllowed: "", dropEffect: "",
    setData: (type: string, value: string) => void data.set(type, value), getData: (type: string) => data.get(type) ?? "",
  };
  fireEvent.dragStart(screen.getByTestId(fromId), { dataTransfer: transfer });
  const to = screen.getByTestId(toId);
  vi.spyOn(to, "getBoundingClientRect").mockReturnValue({ top: 0, height: 30 } as DOMRect);
  const event = (type: string) => Object.assign(new MouseEvent(type, { bubbles: true, cancelable: true, clientY: upper ? 4 : 26 }), { dataTransfer: transfer });
  const accepted = !fireEvent(to, event("dragover"));
  fireEvent(to, event("drop"));
  fireEvent.dragEnd(screen.getByTestId(fromId), { dataTransfer: transfer });
  return accepted;
}

async function show(groups: ThreadGroup[]) {
  stored = groups;
  render(<ThreadTree />);
  await waitFor(() => expect(headings()).toHaveLength(groups.filter((entry) => entry.project_id === "p1" || entry.project_id === "p2").length));
}

beforeEach(() => {
  localStorage.clear();
  sent = [];
  refuse = null;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => backend(input, init)));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  Element.prototype.scrollIntoView ??= () => {};
  useThreadGroupsStore.setState({ groups: [] });
  useEventStore.setState({ activeSection: "agentic-ide", toasts: [] });
  useIdeProjectsStore.setState({ projects: [project("p1"), project("p2")], activeWorkspaceId: null, viewLive: true });
  useIdeThreadsStore.setState({
    layout: "threads", selection: { projectId: "", sessionId: null }, pane: null,
    projectOf: {}, seen: {}, archived: {}, pinned: {}, threadOrder: {}, threadOrderAt: {}, split: [],
  });
  useThreadChatStore.setState({
    sessions: [session("a", 1), session("b", 2), session("c", 3), session("other", 1, "p2")], activeSessionId: null,
    loadCatalog: vi.fn().mockResolvedValue(undefined), loadSessions: vi.fn().mockResolvedValue(undefined),
  });
});

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("lists a project's groups above its loose chats, each chat once", async () => {
  await show([group("g1", "Release", ["c", "a"])]);

  // Inside a group the project's own order holds, not the order of joining.
  expect(rowsIn("thread-group-g1")).toEqual(["a", "c"]);
  expect(rowsIn("thread-project-rows-p1")).toEqual(["a", "c", "b"]);
  expect(rowsIn("thread-project-rows-p2")).toEqual(["other"]);
});

it("lists a chat where its group stands, whatever folder it runs in", async () => {
  await show([group("g1", "Release", ["other"])]);

  expect(rowsIn("thread-group-g1")).toEqual(["other"]);
  expect(screen.getAllByTestId("thread-row-other")).toHaveLength(1);
});

it("leaves out a member that is archived or not loaded, and shows a pinned one under Pinned only", async () => {
  useIdeThreadsStore.setState({ archived: { a: 1 }, pinned: { b: 1 } });
  await show([group("g1", "Release", ["a", "b", "c", "never-loaded"])]);

  expect(rowsIn("thread-group-g1")).toEqual(["c"]);
  expect(screen.getByTestId("thread-pinned-row-b")).toBeTruthy();
});

it("folds a group, remembers it, and says what its chats need", async () => {
  useThreadChatStore.setState({ sessions: [
    session("a", 1, "p1", { running: true }), session("b", 2, "p1", { pending_questions: ["q"] }), session("c", 3)] });
  await show([group("g1", "Release", ["a", "b"])]);

  fireEvent.click(headingButton("g1"));

  expect(headingButton("g1").getAttribute("aria-expanded")).toBe("false");
  expect(rowsIn("thread-project-rows-p1")).toEqual(["c"]);
  expect(screen.getByTestId("thread-group-header-g1").querySelector('[data-status="question"]')).not.toBeNull();
  cleanup();
  render(<ThreadTree />);
  expect(headingButton("g1").getAttribute("aria-expanded")).toBe("false");
});

it("folds and opens a project or a group when something else in the app asks for it", async () => {
  await show([group("g1", "Release", ["a"])]);

  act(() => foldInSidebar("g1", false));
  expect(rowsIn("thread-project-rows-p1")).toEqual(["b", "c"]);
  act(() => { foldInSidebar("g1", true); foldInSidebar("p2", false); });
  expect(rowsIn("thread-group-g1")).toEqual(["a"]);
  expect(screen.queryByTestId("thread-project-rows-p2")).toBeNull();

  // With the sidebar hidden there is no list to hear it; it shows on its return.
  cleanup();
  foldInSidebar("p2", true);
  render(<ThreadTree />);
  expect(rowsIn("thread-project-rows-p2")).toEqual(["other"]);
});

it("takes a chat dropped on a heading, and lets it out beside a loose one", async () => {
  await show([group("g1", "Release", ["a"])]);

  expect(drag("thread-row-b", "thread-group-header-g1")).toBe(true);
  // It stands there at once, before the backend answered.
  expect(rowsIn("thread-group-g1")).toEqual(["a", "b"]);
  await waitFor(() => expect(stored[0].session_ids).toEqual(["a", "b"]));

  drag("thread-row-a", "thread-row-c");
  expect(rowsIn("thread-group-g1")).toEqual(["b"]);
  expect(rowsIn("thread-project-rows-p1")).toEqual(["b", "a", "c"]);
  await waitFor(() => expect(sent.at(-1)).toEqual({ method: "POST", path: "/g1/chats/remove", body: { session_ids: ["a"] } }));
  // Another project's chat is not taken by a drag.
  expect(drag("thread-row-other", "thread-group-header-g1")).toBe(false);
});

it("offers a way out while every chat of the project is grouped", async () => {
  await show([group("g1", "Release", ["a", "b", "c"])]);
  expect(screen.queryByTestId("thread-ungroup-drop-p1")).toBeNull();

  const transfer = { types: [], setData: vi.fn(), getData: () => "", effectAllowed: "", dropEffect: "" };
  fireEvent.dragStart(screen.getByTestId("thread-row-b"), { dataTransfer: transfer });
  fireEvent.drop(screen.getByTestId("thread-ungroup-drop-p1"), { dataTransfer: transfer });

  await waitFor(() => expect(stored[0].session_ids).toEqual(["a", "c"]));
  expect(screen.queryByTestId("thread-ungroup-drop-p1")).toBeNull();
});

it("moves a group by drag, by key and from its menu", async () => {
  await show([group("g1", "One", []), group("g2", "Two", []), group("g3", "Three", [])]);

  drag("thread-group-header-g3", "thread-group-header-g1");
  expect(headings()).toEqual(["g3", "g1", "g2"]);
  await waitFor(() => expect(stored.map((entry) => entry.group_id)).toEqual(["g3", "g1", "g2"]));

  fireEvent.keyDown(headingButton("g1"), { altKey: true, key: "ArrowDown" });
  await waitFor(() => expect(stored.map((entry) => entry.group_id)).toEqual(["g3", "g2", "g1"]));

  fireEvent.contextMenu(screen.getByTestId("thread-group-header-g1"));
  fireEvent.click(screen.getByRole("menuitem", { name: "Move up" }));
  await waitFor(() => expect(stored.map((entry) => entry.group_id)).toEqual(["g3", "g1", "g2"]));
});

it("creates a group from a chat's menu, or joins the one that is found by typing", async () => {
  await show([group("g1", "Auth rewrite", [])]);
  const open = (id: string) => {
    fireEvent.contextMenu(screen.getByTestId(`thread-row-${id}`));
    fireEvent.click(screen.getByRole("menuitem", { name: "Add to group…" }));
    return screen.getByTestId("thread-group-picker-input");
  };

  // The group that matches comes first, so Enter does not make a second, nearly equal one.
  let input = open("a");
  fireEvent.change(input, { target: { value: "auth" } });
  fireEvent.keyDown(input, { key: "Enter" });
  await waitFor(() => expect(rowsIn("thread-group-g1")).toEqual(["a"]));

  input = open("b");
  fireEvent.change(input, { target: { value: "  Release   8 " } });
  fireEvent.click(screen.getByTestId("thread-group-pick-new"));
  await waitFor(() => expect(rowsIn("thread-group-grp_new")).toEqual(["b"]));
  expect(sent.at(-1)?.body).toEqual({ project_id: "p1", name: "Release 8", session_ids: ["b"] });

  fireEvent.contextMenu(screen.getByTestId("thread-row-b"));
  fireEvent.click(screen.getByRole("menuitem", { name: "Remove from “Release 8”" }));
  expect(rowsIn("thread-group-grp_new")).toEqual([]);
});

it("names an empty group from the project's menu; Escape makes none", async () => {
  await show([]);
  const start = () => {
    fireEvent.contextMenu(screen.getByTestId("thread-project-header-p1"));
    fireEvent.click(screen.getByRole("menuitem", { name: "New chat group" }));
    return screen.getByTestId("thread-group-create-p1");
  };

  fireEvent.keyDown(start(), { key: "Escape" });
  expect(screen.queryByTestId("thread-group-create-p1")).toBeNull();
  expect(sent).toEqual([]);

  const input = start();
  fireEvent.change(input, { target: { value: "Release" } });
  fireEvent.submit(input.closest("form")!);
  await waitFor(() => expect(headings()).toEqual(["grp_new"]));
  expect(sent).toHaveLength(1);
  expect(screen.getByText("Drag chats here")).toBeTruthy();
});

it("renames and dissolves a group without losing its chats", async () => {
  await show([group("g1", "Release", ["a"])]);

  fireEvent.keyDown(headingButton("g1"), { key: "F2" });
  const input = screen.getByTestId("thread-group-rename-g1");
  fireEvent.change(input, { target: { value: "Release 9" } });
  fireEvent.submit(input.closest("form")!);
  await waitFor(() => expect(stored[0].name).toBe("Release 9"));

  fireEvent.contextMenu(screen.getByTestId("thread-group-header-g1"));
  fireEvent.click(screen.getByRole("menuitem", { name: /Ungroup/ }));
  await waitFor(() => expect(stored).toEqual([]));
  expect(rowsIn("thread-project-rows-p1")).toEqual(["a", "b", "c"]);
});

it("draws a group's icon, and tries icons and colours in one go", async () => {
  await show([group("g1", "Release", ["a"])]);
  const drawn = () => screen.getByTestId("thread-group-header-g1").querySelector("[data-icon]")!;
  expect(drawn().getAttribute("data-icon")).toBe("layers");

  fireEvent.contextMenu(screen.getByTestId("thread-group-header-g1"));
  fireEvent.click(screen.getByRole("menuitem", { name: "Icon and color…" }));
  fireEvent.click(screen.getByTestId("thread-group-icon-rocket"));
  expect(drawn().getAttribute("data-icon")).toBe("rocket");
  fireEvent.click(screen.getByTestId("thread-group-color-green"));
  expect(drawn().getAttribute("class")).toContain("text-success");
  await waitFor(() => expect(stored[0]).toMatchObject({ icon: "rocket", color: "green" }));
  expect(screen.getByTestId("thread-group-icon-rocket").getAttribute("aria-checked")).toBe("true");

  const emoji = screen.getByTestId("thread-group-emoji") as HTMLInputElement;
  fireEvent.change(emoji, { target: { value: "go" } });
  expect(drawn().getAttribute("data-icon")).toBe("rocket");
  fireEvent.change(emoji, { target: { value: "go 👩‍🚀🚀" } });
  expect(drawn().textContent).toBe("👩‍🚀");
  await waitFor(() => expect(stored[0].icon).toBe("👩‍🚀"));
  expect(emoji.value).toBe("");
});

it("takes one emoji out of whatever was pasted", () => {
  expect(["🇩🇪", "❤️", "👍🏽 ok", "1️⃣", "#", "abc 7", ""].map(firstEmoji)).toEqual(["🇩🇪", "❤️", "👍🏽", "", "", "", ""]);
});

it("takes a refused change back and says why", async () => {
  await show([group("g1", "One", ["a"]), group("g2", "Two", [])]);
  refuse = { status: 409, detail: "taken" };

  await act(() => useThreadGroupsStore.getState().update("g2", { name: "One" }));

  expect(useThreadGroupsStore.getState().groups[1].name).toBe("Two");
  expect(useEventStore.getState().toasts.at(-1)?.message).toBe("This project already has a group with that name.");
});

it("does not let a read that left before a change undo it", async () => {
  await show([group("g1", "One", [])]);
  let release: (response: Response) => void = () => {};
  vi.mocked(fetch).mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
  const stale = useThreadGroupsStore.getState().read();

  await act(() => useThreadGroupsStore.getState().assign("a", "g1"));
  release(answer({ groups: [group("g1", "One", [])] }));
  await act(() => stale);

  expect(rowsIn("thread-group-g1")).toEqual(["a"]);
});

it("starts a new chat inside a group, and opens a shut group for it", async () => {
  await show([group("g1", "Release", ["a"])]);
  fireEvent.click(headingButton("g1"));

  fireEvent.click(screen.getByTestId("thread-group-new-g1"));

  expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: null, groupId: "g1" });
  expect(headingButton("g1").getAttribute("aria-expanded")).toBe("true");
  expect(within(screen.getByTestId("thread-group-rows-g1")).getByText("New thread")).toBeTruthy();
});

it("moves a chat only among the rows of its own group", async () => {
  await show([group("g1", "Release", ["a", "c"])]);

  fireEvent.contextMenu(screen.getByTestId("thread-row-c"));
  fireEvent.click(screen.getByRole("menuitem", { name: "Move up" }));

  expect(rowsIn("thread-group-g1")).toEqual(["c", "a"]);
  fireEvent.contextMenu(screen.getByTestId("thread-row-b"));
  expect((screen.getByRole("menuitem", { name: "Move up" }) as HTMLButtonElement).disabled).toBe(true);
});
