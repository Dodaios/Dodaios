import { act, cleanup, createEvent, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { loadDeferredLocalePartition, loadLocaleChunk } from "@/i18n";
import CodeReviewView from "@/views/codeReview/CodeReviewView";
import type { AgentChatSession } from "@/lib/agentChatApi";
import type { IdeProject } from "@/lib/agenticIdeApi";
import { useReviewFocus } from "@/store/reviewFocus";
import { useEventStore } from "@/store/events";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useThreadSearchStore } from "@/store/threadSearch";
import { startCodingChat, startTeamChat } from "./startCodingChat";
import { THREAD_DRAG_MIME, useThreadChatStore } from "./threadModel";

vi.mock("@/views/codeReview/ReviewChat", () => ({ ReviewChat: () => null }));
vi.mock("@/lib/teamThreadsApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/teamThreadsApi")>()),
  useTeamThreads: () => ({ data: [] }),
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
/** The button of a thread's row that opens it. */
const opener = (testId: string) => within(screen.getByTestId(testId)).getAllByRole("button").find((button) => button.hasAttribute("aria-keyshortcuts") || button.className.includes("cursor-grab"))!;

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  // The search's list (cmdk) scrolls its first row into view; jsdom cannot.
  Element.prototype.scrollIntoView ??= () => {};
  useThreadSearchStore.setState({ open: false });
  useEventStore.setState({ activeSection: "chats" });
  // The store holds the projects; the list reads them itself only while no view does.
  useIdeProjectsStore.setState({ projects: [project("p1", "App"), project("p2", "Site"), project("p3", "Empty")], activeWorkspaceId: null, viewLive: true, action: null });
  useIdeThreadsStore.setState({ layout: "threads", selection: { projectId: "", sessionId: null }, projectOf: {}, seen: {}, archived: {}, pinned: {}, threadOrder: {}, split: [], pane: null });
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
  useReviewFocus.setState({ current: null });
  vi.unstubAllGlobals();
});

function review(thread: string) {
  act(() => useReviewFocus.setState({ current: {
    id: "thread:" + thread, title: "Repeated title", thread, agent: "runner", label: "Runner",
  } }));
}

it("moves the actual sidebar highlight with the review selection and keeps the conversation closed", async () => {
  await Promise.all([loadLocaleChunk("agent_reviews", "en"), loadDeferredLocalePartition("ide", "en")]);
  useEventStore.setState({ activeSection: "code-review" });
  useIdeThreadsStore.setState({ pinned: { old: 1 } });
  const sessions = useThreadChatStore.getState().sessions;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const path = new URL(url, "https://local.test").pathname;
    const body = path.endsWith("/threads") ? { sessions, more: false }
      : path.endsWith("/inbox") ? { rows: [], login: "tester", total: 0 }
      : path.endsWith("/panes") ? { panes: [] } : {};
    return new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } });
  }));
  render(<QueryClientProvider client={new QueryClient()}>
    <ThreadTree/>
    <CodeReviewView/>
  </QueryClientProvider>);
  const inbox = within(screen.getByTestId("code-review"));
  const older = await inbox.findByRole("button", { name: /Old work/ });
  expect(older.isConnected).toBe(true);
  fireEvent.click(older);
  expect(useReviewFocus.getState().current?.thread).toBe("old");
  expect(opener("thread-pinned-row-old").getAttribute("aria-current")).toBe("true");
  fireEvent.click(inbox.getByRole("button", { name: /Rename the module/ }));
  expect(opener("thread-row-asks").getAttribute("aria-current")).toBe("true");
  expect(opener("thread-pinned-row-old").hasAttribute("aria-current")).toBe(false);
  fireEvent.click(inbox.getByRole("button", { name: /Changes/ }));
  expect(opener("thread-row-asks").getAttribute("aria-current")).toBe("true");
  expect(useThreadChatStore.getState().activeSessionId).toBeNull();
  expect(useEventStore.getState().activeSection).toBe("code-review");
});

it("tracks the reviewed session without opening it, changing the chat or marking it read", () => {
  useEventStore.setState({ activeSection: "code-review" });
  useThreadChatStore.setState({ sessions: [
    session("one", "Repeated title", "p1", 1), session("two", "Repeated title", "p1", 2),
  ], activeSessionId: "one" });
  useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "one" }, seen: { two: 1 } });
  render(<ThreadTree/>);
  review("two");
  expect(opener("thread-row-two").getAttribute("aria-current")).toBe("true");
  expect(opener("thread-row-one").hasAttribute("aria-current")).toBe(false);
  expect(screen.getByTestId("thread-row-two").querySelector('[data-status="unseen"]')).toBeTruthy();
  expect(useIdeThreadsStore.getState().selection.sessionId).toBe("one");
  expect(useThreadChatStore.getState().activeSessionId).toBe("one");
  expect(useEventStore.getState().activeSection).toBe("code-review");
  review("one");
  expect(document.querySelectorAll("[data-review-current]")).toHaveLength(1);
  expect(opener("thread-row-two").hasAttribute("aria-current")).toBe(false);
  act(() => useEventStore.setState({ activeSection: "chats" }));
  expect(document.querySelector("[data-review-current]")).toBeNull();
});

it("reveals an older review without persisting the folder change or mounting every session", () => {
  useEventStore.setState({ activeSection: "code-review" });
  useThreadChatStore.setState({ sessions: Array.from({ length: 60 }, (_, i) => session("r" + i, "Work", "p1", i)) });
  render(<ThreadTree/>);
  fireEvent.click(screen.getByRole("button", { name: "Collapse App" }));
  const before = localStorage.getItem("jarvis.ide.threadExpansion.v2");
  const scroll = vi.spyOn(Element.prototype, "scrollIntoView");
  review("r57");
  expect(screen.getByTestId("thread-row-r57").getAttribute("data-review-current")).toBe("thread:r57");
  expect(screen.queryByTestId("thread-row-r58")).toBeNull();
  expect(screen.getByText("Show 56 more")).toBeTruthy();
  expect(scroll).toHaveBeenCalledWith({ block: "nearest", inline: "nearest" });
  scroll.mockRestore();
  review("r58");
  expect(screen.queryByTestId("thread-row-r57")).toBeNull();
  expect(localStorage.getItem("jarvis.ide.threadExpansion.v2")).toBe(before);
  act(() => useReviewFocus.setState({ current: null }));
  expect(screen.queryByTestId("thread-project-rows-p1")).toBeNull();
});

it("locates pinned and archived reviews and has a fallback for filtered or detached rows", () => {
  useEventStore.setState({ activeSection: "code-review" });
  useIdeThreadsStore.setState({ pinned: { old: 1 }, archived: { news: 1 } });
  render(<ThreadTree/>);
  review("old");
  expect(screen.getByTestId("thread-pinned-row-old").getAttribute("data-review-current")).toBe("thread:old");
  review("news");
  expect(screen.getByTestId("thread-archived-row-news").getAttribute("data-review-current")).toBe("thread:news");
  review("outside");
  expect(document.querySelectorAll("[data-review-current]")).toHaveLength(1);
  expect(document.querySelector('[data-review-current="thread:outside"]')?.textContent).toContain("Repeated title");
  expect(useIdeThreadsStore.getState().archived).toEqual({ news: 1 });
});

it("groups the list: Pinned, Projects in Chat mode and switches cleanly to Grid workspaces", () => {
  useIdeThreadsStore.setState({ pinned: { old: 1 }, layout: "threads" });
  render(<ThreadTree />);
  const order = ["thread-tree-pinned", "thread-tree-projects"].map((id) => screen.getByTestId(id));
  expect(order[0].compareDocumentPosition(order[1]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByTestId("sidebar-chat-list").hidden).toBe(false);
  expect(screen.getByTestId("sidebar-grid-list").hidden).toBe(true);
  // A "Recent" group listed every thread a second time; it is gone.
  expect(screen.queryByTestId("thread-tree-recent")).toBeNull();
  expect(screen.getByTestId("ide-thread-tree").querySelector('[data-testid^="thread-recent-row-"]')).toBeNull();
  // What one starts stands in the sidebar's head.
  for (const gone of ["thread-tree-new-thread", "thread-tree-search", "thread-tree-new-team", "thread-tree-voice"]) expect(screen.queryByTestId(gone), gone).toBeNull();
  // Each thread stands once: under its project.
  expect(screen.getAllByText("Review the pull request")).toHaveLength(1);
  // Switching to Grid keeps both lists mounted and reveals the Grid workspaces without flicker.
  act(() => { useIdeThreadsStore.setState({ layout: "grid" }); });
  expect(screen.getByTestId("sidebar-chat-list").hidden).toBe(true);
  expect(screen.getByTestId("sidebar-grid-list").hidden).toBe(false);
});

it("opens every folder that has threads until the person shuts it, and remembers a folder shut by hand", () => {
  const { unmount } = render(<ThreadTree />);
  // Newest activity first, in each project.
  expect(ids(screen.getByTestId("thread-project-p1"), "thread-row-")).toEqual(["news", "old"]);
  expect(ids(screen.getByTestId("thread-project-p2"), "thread-row-")).toEqual(["busy", "asks"]);
  // A folder with nothing in it has nothing to show, so it starts shut.
  expect(screen.getByRole("button", { name: "Expand Empty" })).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Collapse App" }));
  expect(ids(screen.getByTestId("thread-project-p1"), "thread-row-")).toEqual([]);
  unmount();
  render(<ThreadTree />);
  expect(ids(screen.getByTestId("thread-project-p1"), "thread-row-")).toEqual([]);
  expect(ids(screen.getByTestId("thread-project-p2"), "thread-row-")).toEqual(["busy", "asks"]);
});

it("folds a folder's threads in stages — three, five, fifteen, all — and cuts a long title with the full one on hover", () => {
  const long = "A very long thread title that would never fit into a sidebar row of any sensible width at all";
  useThreadChatStore.setState({ sessions: [
    session("long", long, "p1", 1),
    ...Array.from({ length: 40 }, (_unused, index) => session(`s${index}`, `Thread ${index}`, "p1", index + 2)),
  ] });
  render(<ThreadTree />);
  const folder = screen.getByTestId("thread-project-p1");
  expect(ids(folder, "thread-row-")).toHaveLength(3);
  const title = within(screen.getByTestId("thread-row-long")).getByText(long);
  expect(title.className).toContain("truncate");
  expect(title.getAttribute("title")).toBe(long);
  fireEvent.click(within(folder).getByText("Show 38 more"));
  expect(ids(folder, "thread-row-")).toHaveLength(5);
  fireEvent.click(within(folder).getByText("Show 36 more"));
  expect(ids(folder, "thread-row-")).toHaveLength(15);
  fireEvent.click(within(folder).getByText("Show 26 more"));
  expect(ids(folder, "thread-row-")).toHaveLength(41);
  fireEvent.click(within(folder).getByText("Show less"));
  expect(ids(folder, "thread-row-")).toHaveLength(3);
});

it("shows on each row what the thread is doing, from the session itself", () => {
  useIdeThreadsStore.setState({ seen: { news: NOW - 60 * 60_000, old: NOW } });
  render(<ThreadTree />);
  const status = (id: string) => screen.getByTestId(`thread-row-${id}`).querySelector("[data-status]")?.getAttribute("data-status") ?? null;
  expect(status("busy")).toBe("running");
  const ring = screen.getByTestId("thread-row-busy").querySelector('svg[data-status="running"]');
  expect(ring?.classList.contains("animate-spin")).toBe(true);
  expect(ring?.getAttribute("aria-label")).toBeTruthy();
  expect(ring?.querySelector("circle")?.getAttribute("pathLength")).toBe("100");
  expect(status("asks")).toBe("question");
  // Changed since it was last looked at.
  expect(status("news")).toBe("unseen");
  expect(status("old")).toBeNull();
  // A folder shut by hand still says that one of its threads is working.
  fireEvent.click(screen.getByRole("button", { name: "Collapse Site" }));
  const folded = within(screen.getByTestId("thread-project-header-p2")).getByLabelText("1 working");
  expect(folded.classList.contains("thread-spinner")).toBe(true);
  expect(folded.getAttribute("aria-hidden")).toBeNull();
});

it("writes out at a row's end only what waits for the person; work keeps its spinner and news its dot", () => {
  useThreadChatStore.setState({ sessions: [
    session("approve", "Run the migration", "p1", 1, { running: true, pending_approvals: ["a"] }),
    session("ask", "Choose a name", "p1", 2, { running: true, pending_questions: ["q"] }),
    session("plan", "Plan the importer", "p1", 3, { needs: "plan" }),
    session("key", "Deploy the site", "p1", 4, { running: true, needs: "credential" }),
    session("wait", "Run the tests", "p1", 5, { running: true, waiting_on: ["npm test"] }),
    session("fail", "Fix the build", "p1", 6, { needs: "failed" }),
    session("work", "Write the parser", "p1", 7, { running: true }),
    session("fresh", "Review the diff", "p1", 8),
    session("rest", "Rename a file", "p1", 9, { needs: "reply" }),
  ] });
  useIdeThreadsStore.setState({ seen: { fresh: NOW - 60 * 60_000, rest: NOW, fail: NOW } });
  render(<ThreadTree />);
  // The folder opens in stages; two clicks show all nine.
  fireEvent.click(screen.getByText(/^Show \d+ more$/));
  fireEvent.click(screen.getByText(/^Show \d+ more$/));
  const mark = (id: string) => screen.getByTestId(`thread-row-${id}`).querySelector("[data-status]");
  const words = (id: string) => [mark(id)?.getAttribute("data-status"), mark(id)?.textContent];
  expect(words("approve")).toEqual(["approval", "Needs approval"]);
  expect(words("ask")).toEqual(["question", "Needs answer"]);
  expect(words("plan")).toEqual(["plan", "Plan ready"]);
  expect(words("key")).toEqual(["access", "Needs access"]);
  // A plan to decide on wears the colour of something ready, the requests the warning colour.
  expect(mark("plan")?.getAttribute("data-tone")).toBe("ready");
  for (const id of ["approve", "ask", "key"]) expect(mark(id)?.getAttribute("data-tone")).toBe("ask");
  // An agent that works keeps the spinner, also while it waits for its own background tasks: it does not wait for the person.
  expect(words("work")).toEqual(["running", ""]);
  expect(words("wait")).toEqual(["running", ""]);
  // News since the last look is the dot, without a word.
  expect(words("fresh")).toEqual(["unseen", ""]);
  expect(mark("fresh")?.getAttribute("aria-label")).toBe("New activity");
  // A failed turn and a closing question mark are a thread at rest.
  expect(mark("fail")).toBeNull();
  expect(mark("rest")).toBeNull();
  // The short word carries its full sentence on hover.
  expect(mark("approve")?.getAttribute("title")).toBe("Waiting for your approval");
  // What needs the person stays beside the row's actions; the rest gives them its place.
  for (const id of ["approve", "ask", "plan", "key"]) expect(mark(id)?.parentElement?.className).not.toContain("hidden");
  for (const id of ["wait", "fresh", "work"]) expect(mark(id)?.parentElement?.className).toContain("group-hover/thread:hidden");
  // A folder shut by hand names the most pressing need of its threads.
  fireEvent.click(screen.getByRole("button", { name: "Collapse App" }));
  const header = screen.getByTestId("thread-project-header-p1");
  expect(header.querySelector("[data-status]")?.textContent).toBe("Needs answer");
  // While the folder's actions show, the word gives them its place and a dot of its colour stays: the name keeps its room.
  expect(header.querySelector("[data-status]")?.className).toContain("group-hover:hidden");
  const dot = within(header).getByRole("img", { name: "Needs answer" });
  expect(dot.className).toContain("hidden group-hover:block");
  // The actions unfold on hover or when one of them is focused, not because the folder's own button holds the focus.
  expect(screen.getByTestId("thread-new-p1").parentElement?.className).not.toContain("group-focus-within:w-auto");
  // Only threads that work on their own count as working.
  expect(within(header).getByLabelText("2 working")).toBeTruthy();
});

it("keeps a pinned question visible alongside actions until it is answered", () => {
  const waiting = session("ask", "Choose a name", "p1", 1, { running: true, pending_questions: ["q"] });
  useThreadChatStore.setState({ sessions: [waiting] });
  useIdeThreadsStore.setState({ pinned: { ask: 1 } });
  render(<ThreadTree />);
  const row = screen.getByTestId("thread-pinned-row-ask");
  fireEvent.mouseEnter(row);
  const mark = row.querySelector('[data-status="question"]');
  expect(mark).toBeTruthy();
  expect(mark?.parentElement?.className).not.toContain("hidden");
  expect(row.querySelector('[data-status="running"]')).toBeNull();
  act(() => useThreadChatStore.setState({ sessions: [{ ...waiting, pending_questions: [] }] }));
  expect(row.querySelector('[data-status="question"]')).toBeNull();
  expect(row.querySelector('[data-status="running"]')).toBeTruthy();
});

it("surfaces older deferred questions and marks a collapsed project until answered", () => {
  const recent = Array.from({ length: 22 }, (_, i) => session("r" + i, "Recent " + i, "p1", i));
  const waiting = session("older", "Choose a file", "p1", 90, { needs: "question" });
  useThreadChatStore.setState({ sessions: [...recent, waiting] });
  render(<ThreadTree />);
  expect(screen.getByTestId("thread-row-older").querySelector('[data-status="question"]')).toBeTruthy();
  expect(screen.getByText("Show 19 more")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Collapse App" }));
  const header = screen.getByTestId("thread-project-header-p1");
  expect(header.querySelector('[data-status="question"]')).toBeTruthy();
  act(() => useThreadChatStore.setState({ sessions: [...recent, { ...waiting, needs: "" }] }));
  expect(header.querySelector('[data-status="question"]')).toBeNull();
});

it("keeps a pinned question visible alongside actions until it is answered", () => {
  const waiting = session("ask", "Choose a name", "p1", 1, { running: true, pending_questions: ["q"] });
  useThreadChatStore.setState({ sessions: [waiting] });
  useIdeThreadsStore.setState({ pinned: { ask: 1 } });
  render(<ThreadTree />);
  const row = screen.getByTestId("thread-pinned-row-ask");
  fireEvent.mouseEnter(row);
  const mark = row.querySelector('[data-status="question"]');
  expect(mark).toBeTruthy();
  expect(mark?.parentElement?.className).not.toContain("hidden");
  expect(row.querySelector('[data-status="running"]')).toBeNull();
  act(() => useThreadChatStore.setState({ sessions: [{ ...waiting, pending_questions: [] }] }));
  expect(row.querySelector('[data-status="question"]')).toBeNull();
  expect(row.querySelector('[data-status="running"]')).toBeTruthy();
});

it("surfaces older deferred questions and marks a collapsed project until answered", () => {
  const recent = Array.from({ length: 22 }, (_, i) => session("r" + i, "Recent " + i, "p1", i));
  const waiting = session("older", "Choose a file", "p1", 90, { needs: "question" });
  useThreadChatStore.setState({ sessions: [...recent, waiting] });
  render(<ThreadTree />);
  expect(screen.getByTestId("thread-row-older").querySelector('[data-status="question"]')).toBeTruthy();
  expect(screen.getByText("Show 19 more")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Collapse App" }));
  const header = screen.getByTestId("thread-project-header-p1");
  expect(header.querySelector('[data-status="question"]')).toBeTruthy();
  act(() => useThreadChatStore.setState({ sessions: [...recent, { ...waiting, needs: "" }] }));
  expect(header.querySelector('[data-status="question"]')).toBeNull();
});

it("shows the question mark for deferred end-of-turn jarvis-ask questions and keeps it visible when the row is focused", () => {
  useThreadChatStore.setState({
    sessions: [
      session("deferred-ask", "Waiting on confirmation", "p1", 1, { running: false, pending_questions: [], needs: "question" }),
    ],
  });
  render(<ThreadTree />);
  const row = screen.getByTestId("thread-row-deferred-ask");
  const mark = row.querySelector('[data-status="question"]');
  expect(mark).toBeTruthy();
  // Clicking the row to open it focuses the row button; the status slot must not hide on focus-within.
  expect(mark?.parentElement?.className).not.toContain("group-focus-within/thread:hidden");
  expect(screen.getByTestId("thread-actions-deferred-ask").className).not.toContain("group-focus-within/thread:");
});

it("opens a thread in the main area from any page, and marks it only while it is on screen", () => {
  render(<ThreadTree />);
  expect(useEventStore.getState().activeSection).toBe("chats");
  const row = () => opener("thread-row-news");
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
  expect(screen.getByTestId("thread-row-news").querySelector('[data-status="unseen"]')).toBeTruthy();
});

it("shows Grid workspaces while in grid layout and leaves grid when a thread is opened", () => {
  act(() => { useEventStore.setState({ activeSection: "agentic-ide-classic" }); useIdeThreadsStore.setState({ layout: "grid" }); });
  render(<ThreadTree />);
  // While the grid is on screen the Grid workspace list is visible and no thread is "the one on screen".
  expect(screen.getByTestId("sidebar-grid-list").hidden).toBe(false);
  expect(screen.getByTestId("sidebar-chat-list").hidden).toBe(true);
  expect(screen.getByTestId("thread-tree-projects").querySelector('[aria-current="page"]')).toBeNull();
  act(() => { useIdeThreadsStore.setState({ layout: "threads" }); });
  expect(screen.getByTestId("sidebar-chat-list").hidden).toBe(false);
  expect(screen.getByTestId("sidebar-grid-list").hidden).toBe(true);
  fireEvent.click(opener("thread-row-old"));
  expect(useIdeThreadsStore.getState().layout).toBe("threads");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");
});

it("shows the draft a new chat opened, also in a folder the person had shut", () => {
  localStorage.setItem("jarvis.ide.threadExpansion.v2", JSON.stringify({ p1: false, p2: false }));
  render(<ThreadTree />);
  act(() => startTeamChat());
  expect(within(screen.getByTestId("thread-project-p1")).getByText("New team thread").closest('[aria-current="page"]')).toBeTruthy();
  act(() => startCodingChat());
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");
  expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: null });
  expect(within(screen.getByTestId("thread-project-p1")).getByText("New thread").closest('[aria-current="page"]')).toBeTruthy();
});

it("opens the search its button in the sidebar's head asks for", async () => {
  render(<ThreadTree />);
  expect(screen.queryByTestId("thread-search")).toBeNull();
  act(() => useThreadSearchStore.getState().setOpen(true));
  expect(await screen.findByTestId("thread-search")).toBeTruthy();
  act(() => useThreadSearchStore.getState().setOpen(false));
});

it("asks the coding view to connect a folder, and brings that view on screen for it", () => {
  render(<ThreadTree />);
  fireEvent.click(screen.getByRole("button", { name: "Connect project" }));
  expect(useIdeProjectsStore.getState().action?.kind).toBe("connect-project");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");
});

it("shows Pinned only while something is pinned", () => {
  render(<ThreadTree />);
  expect(screen.queryByTestId("thread-tree-pinned")).toBeNull();
  expect(screen.queryByText("Pinned")).toBeNull();
  act(() => useIdeThreadsStore.getState().setPinned("old", true));
  expect(within(screen.getByTestId("thread-tree-pinned")).getByText("Pinned")).toBeTruthy();
  act(() => useIdeThreadsStore.getState().setPinned("old", false));
  expect(screen.queryByTestId("thread-tree-pinned")).toBeNull();
});

it("pins a thread with the pin on its row: it stands under Pinned instead of in its folder, and the same pin lets it go back", () => {
  render(<ThreadTree />);
  const pin = screen.getByTestId("thread-pin-news");
  expect(pin.getAttribute("aria-label")).toBe("Pin chat: Review the pull request");
  fireEvent.click(pin);
  expect(ids(screen.getByTestId("thread-tree-pinned"), "thread-pinned-row-")).toEqual(["news"]);
  expect(ids(screen.getByTestId("thread-project-p1"), "thread-row-")).toEqual(["old"]);
  expect(Object.keys(JSON.parse(localStorage.getItem("jarvis.agenticIde.threadPinned.v1") ?? "{}"))).toEqual(["news"]);
  // The pinned row opens the thread like any other.
  fireEvent.click(opener("thread-pinned-row-news"));
  expect(useIdeThreadsStore.getState().selection.sessionId).toBe("news");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");

  expect(screen.getByTestId("thread-pinned-pin-news").getAttribute("aria-label")).toBe("Unpin chat: Review the pull request");
  fireEvent.click(screen.getByTestId("thread-pinned-pin-news"));
  expect(screen.queryByTestId("thread-tree-pinned")).toBeNull();
  expect(ids(screen.getByTestId("thread-project-p1"), "thread-row-")).toEqual(["news", "old"]);
});

it("pins from the row menu too, and unpins from the pinned row's menu", () => {
  render(<ThreadTree />);
  fireEvent.contextMenu(screen.getByTestId("thread-row-old"));
  fireEvent.click(screen.getByRole("menuitem", { name: "Pin chat" }));
  expect(ids(screen.getByTestId("thread-tree-pinned"), "thread-pinned-row-")).toEqual(["old"]);
  fireEvent.contextMenu(screen.getByTestId("thread-pinned-row-old"));
  fireEvent.click(screen.getByRole("menuitem", { name: "Unpin chat" }));
  expect(screen.queryByTestId("thread-tree-pinned")).toBeNull();
});

it("pins a thread dragged onto Pinned, and takes nothing else that is dragged there", () => {
  useIdeThreadsStore.setState({ pinned: { old: 1 } });
  render(<ThreadTree />);
  const pinned = screen.getByTestId("thread-tree-pinned");
  const drag = (types: string[], data: Record<string, string>) => ({ dataTransfer: { types, getData: (type: string) => data[type] ?? "", dropEffect: "none" } });

  // A file from the desktop is not a thread: the group does not offer itself.
  const foreign = createEvent.dragOver(pinned, drag(["Files"], {}));
  fireEvent(pinned, foreign);
  expect(foreign.defaultPrevented).toBe(false);
  expect(pinned.getAttribute("data-drop-active")).toBeNull();

  const over = createEvent.dragOver(pinned, drag([THREAD_DRAG_MIME], { [THREAD_DRAG_MIME]: "busy" }));
  fireEvent(pinned, over);
  expect(over.defaultPrevented).toBe(true);
  expect(pinned.getAttribute("data-drop-active")).toBe("true");
  fireEvent.drop(pinned, drag([THREAD_DRAG_MIME], { [THREAD_DRAG_MIME]: "busy" }));
  expect(ids(pinned, "thread-pinned-row-")).toEqual(["busy", "old"]);
  expect(pinned.getAttribute("data-drop-active")).toBeNull();
});

it("takes an archived thread out of Pinned", () => {
  useIdeThreadsStore.setState({ pinned: { old: 1 } });
  render(<ThreadTree />);
  expect(ids(screen.getByTestId("thread-tree-pinned"), "thread-pinned-row-")).toEqual(["old"]);
  act(() => useIdeThreadsStore.getState().archiveThread("old"));
  expect(screen.queryByTestId("thread-tree-pinned")).toBeNull();
  expect(useIdeThreadsStore.getState().pinned).toEqual({});
});

it("lists every folder, the pinned ones first", () => {
  const many = Array.from({ length: 9 }, (_unused, index) => project(`f${index}`, `Folder ${index}`));
  useIdeProjectsStore.setState({ projects: [...many.slice(0, 8), { ...many[8], pinned: true } as IdeProject] });
  render(<ThreadTree />);
  expect(ids(screen.getByTestId("thread-tree-projects"), "thread-project-header-")).toEqual(["f8", "f0", "f1", "f2", "f3", "f4", "f5", "f6", "f7"]);
});

it("says so when nothing is there yet, and says it is loading while the list has not been read", () => {
  useIdeProjectsStore.setState({ projects: [], loaded: false });
  useThreadChatStore.setState({ sessions: [] });
  render(<ThreadTree />);
  // A window that just started: an empty list is not "no projects" yet.
  expect(within(screen.getByTestId("thread-tree-projects")).getByRole("status").textContent).toBe("Loading…");
  expect(screen.queryByText("Connect a folder to start a project.")).toBeNull();
  act(() => useIdeProjectsStore.getState().publish([], null));
  expect(screen.getByText("Connect a folder to start a project.")).toBeTruthy();
});
