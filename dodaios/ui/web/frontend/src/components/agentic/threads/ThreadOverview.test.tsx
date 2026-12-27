import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EMPTY_TIMELINE, reduceEvents, type TimelineItem } from "@/components/agentchat/reduce";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useSideFileStore } from "@/store/sideFile";
import { useThreadSubagentsStore } from "@/store/threadSubagents";
import { useThreadTerminalsStore } from "@/store/threadTerminals";
import type { PaneChanges } from "../paneChangesApi";
import type { SessionGitHubStatus } from "../useSessionGitHub";

const mocks = vi.hoisted(() => ({
  github: { status: null as unknown },
  loadPaneChanges: vi.fn(),
  openLink: vi.fn(),
  fetchGitOverview: vi.fn(),
  fetchDevServers: vi.fn(),
}));
vi.mock("@/lib/devServersApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/devServersApi")>()),
  fetchDevServers: mocks.fetchDevServers,
}));
vi.mock("../useSessionGitHub", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../useSessionGitHub")>()),
  useThreadGitHub: () => ({ status: mocks.github.status, loading: false, refresh: () => {} }),
}));
vi.mock("../paneChangesApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../paneChangesApi")>()),
  loadPaneChanges: mocks.loadPaneChanges,
  cachedPaneChanges: () => null,
}));
vi.mock("../sidePanel/git/gitOverviewApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../sidePanel/git/gitOverviewApi")>()),
  fetchGitOverview: mocks.fetchGitOverview,
}));
vi.mock("@/components/agentic/sidePanel/browser/ideBrowserLinks", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/agentic/sidePanel/browser/ideBrowserLinks")>()),
  openLink: mocks.openLink,
}));

import { OVERVIEW_FILES_SHOWN, OVERVIEW_LINKS_SHOWN, OVERVIEW_REQUESTS_SHOWN, OVERVIEW_TASKS_SHOWN, ThreadOverview } from "./ThreadOverview";
import { resetThreadOverviewBranchCache } from "./ThreadOverviewBranch";

function github(overrides: Partial<SessionGitHubStatus> = {}): SessionGitHubStatus {
  return {
    repo: "owner/repo", branch: "feat/login", url: "https://github.com/owner/repo/pull/7", title: "Fix the login test",
    owned: true, published: true, available: true, reason: "", fetched_at: 1, state: "open", number: 7,
    ci_stale: false, merge_status: "blocked", review: "", additions: 40, deletions: 3,
    ci: { state: "failure", url: "", total: 1, passed: 0, failed: 1, pending: 0, running: 0, names: [], commit: "" },
    ...overrides,
  };
}

function changes(overrides: Partial<PaneChanges> = {}): PaneChanges {
  return {
    available: true, reason: "", branch: "feat/login", folderTotal: 2, ownCheckout: false, truncated: false, base: "", sinceMs: 0, generated: 0,
    files: [
      { path: "src/login.ts", status: "modified", added: 12, removed: 4, is_directory: false },
      { path: "src/menu.ts", status: "modified", added: 3, removed: 0, is_directory: false },
    ] as PaneChanges["files"],
    ...overrides,
  };
}

let seq = 0;
const event = (kind: string, payload: Record<string, unknown>, ts = 1000) => ({ seq: (seq += 1), ts_ms: ts, kind, payload });

/** A thread whose agent edited these files, one call each, and may keep a to-do list. */
function thread(paths: string[], todos?: { content: string; status: string; activeForm?: string }[]): TimelineItem[] {
  seq = 0;
  const calls = paths.flatMap((path, index) => [
    event("tool_call", { turn_id: "t1", call_id: `c${index}`, name: "Edit", input: { file_path: path, old_string: "a", new_string: "b\nc" } }, 1100 + index),
    event("tool_result", { turn_id: "t1", call_id: `c${index}`, output: "ok", is_error: false, duration_ms: 5 }, 1100 + index),
  ]);
  const list = todos ? [
    event("tool_call", { turn_id: "t1", call_id: "todo", name: "TodoWrite", input: { todos } }, 1050),
    event("tool_result", { turn_id: "t1", call_id: "todo", output: "ok", is_error: false, duration_ms: 1 }, 1051),
  ] : [];
  return reduceEvents(EMPTY_TIMELINE, [
    event("user_message", { text: "fix it" }),
    event("turn_started", { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" }),
    ...list, ...calls,
  ]).items;
}

/** A thread whose agent still works: what runs beside it, and what it has said so far. */
function working({ tasks = [], answers = [], waitingOn }: { tasks?: Record<string, unknown>[]; answers?: string[]; waitingOn?: string[] }): TimelineItem[] {
  seq = 0;
  return reduceEvents(EMPTY_TIMELINE, [
    event("user_message", { text: "run the tests" }),
    event("turn_started", { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" }),
    ...answers.map((text, index) => event("assistant_text", { turn_id: "t1", message_id: `m${index}`, text }, 1100 + index)),
    ...(tasks.length ? [event("background_tasks", { turn_id: "t1", tasks }, 1200)] : []),
    ...(waitingOn ? [event("background_wait", { turn_id: "t1", tasks: waitingOn }, 1300)] : []),
  ]).items;
}

const onHide = vi.fn();
const onNavigate = vi.fn();

function show(items: TimelineItem[] = [], extra: Partial<Parameters<typeof ThreadOverview>[0]> = {}) {
  return render(<ThreadOverview sessionId="s1" updatedMs={2} folder="/repo" workspaceId={null} items={items} running={false}
    floating={false} maxHeight={600} onHide={onHide} onNavigate={onNavigate} {...extra} />);
}

beforeEach(() => {
  localStorage.clear();
  resetThreadOverviewBranchCache();
  mocks.github.status = null;
  mocks.loadPaneChanges.mockReset().mockResolvedValue(changes());
  mocks.fetchGitOverview.mockReset().mockResolvedValue({
    available: false, reason: "", root: "", branch: "", detached: false, head: "",
    default_branch: "main", branches: [], remote_branches: [], truncated: false,
    github: { available: false, reason: "", code: "", repo: "", suggested_repo: "", source: "", repo_url: "", fetched_at: 0 },
  });
  mocks.openLink.mockReset().mockResolvedValue(undefined);
  mocks.fetchDevServers.mockReset().mockResolvedValue({ available: true, local: true, servers: [] });
  onHide.mockReset();
  onNavigate.mockReset();
  useIdeSidePanelStore.setState({ open: false });
  useSideFileStore.setState({ file: null, nonce: 0 });
  useThreadTerminalsStore.setState({ folder: "/repo", open: false, shells: [], active: {} });
  useThreadSubagentsStore.setState({ sessionId: null, rows: [], open: null });
});

afterEach(() => cleanup());

describe("ThreadOverview", () => {
  it("says what the thread's folder holds: its uncommitted files, its name and its branch", async () => {
    show();
    await waitFor(() => expect(screen.getByTestId("thread-overview-changes-count").textContent).toBe("2 files"));
    expect(mocks.loadPaneChanges).toHaveBeenCalledWith({ workspaceId: "", pane: "", folder: "/repo" }, "pane");
    expect(screen.getByTestId("thread-overview-changes").textContent).toContain("+15 -4");
    expect(screen.getByTestId("thread-overview-files").textContent).toContain("repo");
    expect(screen.getByTestId("thread-overview-branch").textContent).toBe("feat/login");
  });

  it("lists the folder's running web servers, opens one, and does not repeat it among the links", async () => {
    const answers = ["The shop runs at `http://localhost:5173/`, its API docs at http://localhost:5173/docs"];
    const { rerender } = show(working({ answers }));
    await waitFor(() => expect(mocks.fetchDevServers).toHaveBeenCalledWith("s1", expect.anything()));
    expect(screen.queryByTestId("thread-overview-servers")).toBeNull();
    expect(screen.getAllByTestId("thread-overview-link")).toHaveLength(2);

    mocks.fetchDevServers.mockResolvedValue({
      available: true, local: true,
      servers: [{ id: "7:1:5173", port: 5173, url: "http://localhost:5173", name: "vite", since_ms: Date.now() }],
    });
    rerender(<ThreadOverview sessionId="s1" updatedMs={3} folder="/repo" workspaceId={null} items={working({ answers })} running={false}
      floating={false} maxHeight={600} onHide={onHide} onNavigate={onNavigate} />);
    fireEvent.click(within(await screen.findByTestId("thread-overview-servers")).getByText("localhost:5173"));
    expect(mocks.openLink).toHaveBeenCalledWith("http://localhost:5173");
    expect(onNavigate).toHaveBeenCalled();
    expect(screen.getAllByTestId("thread-overview-link").map((link) => link.textContent)).toEqual([expect.stringContaining("/docs")]);
  });

  it("shows no count before the folder was read, and none it could not read", async () => {
    mocks.loadPaneChanges.mockResolvedValue(changes({ available: false, reason: "not a repository", files: [], branch: "" }));
    show();
    await waitFor(() => expect(mocks.loadPaneChanges).toHaveBeenCalled());
    await act(async () => { await Promise.resolve(); });
    expect(screen.queryByTestId("thread-overview-changes-count")).toBeNull();
    expect(screen.queryByTestId("thread-overview-branch")).toBeNull();
    expect(screen.queryByTestId("thread-overview-prs")).toBeNull();
    expect(screen.queryByTestId("thread-overview-edited")).toBeNull();
    expect(screen.queryByTestId("thread-overview-plan")).toBeNull();
  });

  it("opens the side panel on the tab an entry names, and opens the Git tab from the branch dropdown", async () => {
    show();
    for (const [row, tab] of [["changes", "changes"], ["files", "files"]] as const) {
      useIdeSidePanelStore.setState({ open: false });
      fireEvent.click(screen.getByTestId(`thread-overview-${row}`));
      const panel = useIdeSidePanelStore.getState();
      expect(panel.open).toBe(true);
      expect(panel.active).toBe(tab);
    }
    useIdeSidePanelStore.setState({ open: false });
    fireEvent.click(screen.getByTestId("thread-overview-git"));
    expect(screen.getByTestId("thread-overview-branch-menu")).toBeTruthy();
    fireEvent.click(screen.getByTestId("thread-overview-open-git-tab"));
    expect(useIdeSidePanelStore.getState()).toMatchObject({ open: true, active: "git" });
    expect(onNavigate).toHaveBeenCalledTimes(3);
  });

  it("pulls the terminal up, and leaves one that is already up alone", async () => {
    show();
    expect(screen.queryByTestId("thread-overview-terminal-count")).toBeNull();
    fireEvent.click(screen.getByTestId("thread-overview-terminal"));
    expect(useThreadTerminalsStore.getState().open).toBe(true);
    expect(screen.getByTestId("thread-overview-terminal-count").textContent).toBe("1");
    fireEvent.click(screen.getByTestId("thread-overview-terminal"));
    expect(useThreadTerminalsStore.getState().open).toBe(true);
    expect(useThreadTerminalsStore.getState().shells).toHaveLength(1);
  });

  it("lists the thread's pull requests with how each stands, and opens one", async () => {
    mocks.github.status = github({ others: [github({ number: 9, state: "merged", url: "https://github.com/owner/repo/pull/9", title: "Tidy the menu" })] });
    show();
    expect(screen.getByTestId("thread-overview-prs").textContent).toContain("Pull requests");
    expect(screen.getByTestId("thread-overview-pr-7").textContent).toContain("Fix the login test");
    expect(screen.getByTestId("thread-overview-pr-7").textContent).toContain("+40 -3");
    expect(screen.getByTestId("thread-overview-pr-state-7").textContent).toBe("Checks failed");
    expect(screen.getByTestId("thread-overview-pr-state-9").textContent).toBe("Merged");
    fireEvent.click(screen.getByTestId("thread-overview-pr-9"));
    expect(mocks.openLink).toHaveBeenCalledWith("https://github.com/owner/repo/pull/9");
    expect(onNavigate).toHaveBeenCalledTimes(1);
  });

  it("folds a long list of pull requests behind one row", async () => {
    const others = [8, 9, 10, 11].map((number) => github({ number, url: `https://github.com/owner/repo/pull/${number}` }));
    mocks.github.status = github({ others, more: 2 });
    show();
    expect(screen.getAllByTestId(/^thread-overview-pr-\d+$/)).toHaveLength(OVERVIEW_REQUESTS_SHOWN);
    expect(screen.getByTestId("thread-overview-prs").textContent).toContain("5+");
    fireEvent.click(screen.getByTestId("thread-overview-prs-more"));
    expect(screen.getAllByTestId(/^thread-overview-pr-\d+$/)).toHaveLength(5);
  });

  it("lists the files the agent edited, newest first, and opens one beside the conversation with its changes", async () => {
    show(thread(["/repo/src/login.ts", "/repo/src/menu.ts"]));
    const rows = screen.getAllByTestId("thread-overview-file");
    expect(rows.map((row) => row.textContent)).toEqual(["menu.ts+2 -1", "login.ts+2 -1"]);
    fireEvent.click(rows[1]);
    const file = useSideFileStore.getState().file;
    expect(file).toMatchObject({ path: "/repo/src/login.ts", folder: "/repo" });
    expect(file?.diff).toHaveLength(1);
    expect(useIdeSidePanelStore.getState()).toMatchObject({ open: true, active: "file" });
    expect(onNavigate).toHaveBeenCalledTimes(1);
  });

  it("names the folder of two edited files that share a name, and folds a long list", async () => {
    const paths = ["/repo/a/index.ts", "/repo/b/index.ts", "/repo/c.ts", "/repo/d.ts", "/repo/e.ts", "/repo/f.ts"];
    show(thread(paths));
    expect(screen.getAllByTestId("thread-overview-file")).toHaveLength(OVERVIEW_FILES_SHOWN);
    fireEvent.click(screen.getByTestId("thread-overview-edited-more"));
    const rows = screen.getAllByTestId("thread-overview-file").map((row) => row.textContent);
    expect(rows).toHaveLength(paths.length);
    expect(rows).toContain("index.tsa+2 -1");
    expect(rows).toContain("index.tsb+2 -1");
    expect(rows).toContain("c.ts+2 -1");
  });

  it("lists what runs beside the agent while it works, each with its clock", async () => {
    show(working({ tasks: [
      { id: "b1", text: "Run the full test suite", kind: "shell" },
      { id: "m1", text: "Watch the deploy", kind: "task" },
    ] }), { running: true });
    expect(screen.getByTestId("thread-overview-tasks").textContent).toContain("Background tasks2");
    const rows = screen.getAllByTestId("thread-overview-task");
    expect(rows.map((row) => row.getAttribute("data-kind"))).toEqual(["shell", "task"]);
    expect(rows[0].textContent).toMatch(/^Run the full test suite\d/);
    // A shell has nothing to open: its row is no button.
    expect(rows[0].tagName).toBe("DIV");
  });

  it("restores only the latest background tasks from persisted thread events", async () => {
    const history = [
      event("user_message", { text: "Build and test" }),
      event("turn_started", { turn_id: "t1", runner: "claude-cli" }),
      event("background_tasks", { turn_id: "t1", tasks: [
        { id: "build", text: "Build the bundle", kind: "shell" },
        { id: "test", text: "Run tests", kind: "shell" },
      ] }, 1100),
      event("background_wait", { turn_id: "t1", tasks: ["Build the bundle", "Run tests"] }, 1200),
      event("background_tasks", { turn_id: "t1", tasks: [
        { id: "test", text: "Run tests", kind: "shell" },
      ] }, 1300),
      event("background_wait", { turn_id: "t1", tasks: ["Run tests"] }, 1300),
    ];
    const persisted: typeof history = JSON.parse(JSON.stringify(history));
    show(reduceEvents(EMPTY_TIMELINE, persisted).items, { running: true });
    const rows = screen.getAllByTestId("thread-overview-task");
    expect(rows.map((row) => row.getAttribute("data-kind"))).toEqual(["shell"]);
    expect(rows[0].textContent).toMatch(/^Run tests\d/);
    expect(screen.queryByText("Build the bundle")).toBeNull();
    await waitFor(() => expect(mocks.loadPaneChanges).toHaveBeenCalled());
  });

  it("opens a background agent's conversation, once the thread knows that agent", async () => {
    const items = working({ tasks: [{ id: "a1", text: "Review the diff", kind: "agent", agent_id: "call-1" }] });
    const { rerender } = show(items, { running: true });
    expect(screen.getByTestId("thread-overview-task").tagName).toBe("DIV");
    act(() => useThreadSubagentsStore.setState({ sessionId: "s1", rows: [{ id: "call-1", parentId: null, depth: 0, title: "Review the diff", agentType: "", model: "", status: "running", waiting: false }] }));
    rerender(<ThreadOverview sessionId="s1" updatedMs={2} folder="/repo" workspaceId={null} items={items} running
      floating={false} maxHeight={600} onHide={onHide} onNavigate={onNavigate} />);
    fireEvent.click(screen.getByTestId("thread-overview-task"));
    expect(useThreadSubagentsStore.getState().open).toEqual({ sessionId: "s1", id: "call-1" });
    expect(onNavigate).toHaveBeenCalledTimes(1);
  });

  it("names what a waiting turn waits for, folds a long list, and drops it all once the turn is over", async () => {
    const waitingOn = ["one", "two", "three", "four", "five", "six"];
    const { rerender } = show(working({ waitingOn }), { running: true });
    expect(screen.getAllByTestId("thread-overview-task")).toHaveLength(OVERVIEW_TASKS_SHOWN);
    fireEvent.click(screen.getByTestId("thread-overview-tasks-more"));
    expect(screen.getAllByTestId("thread-overview-task").map((row) => row.textContent)).toEqual(waitingOn);
    const over = reduceEvents({ ...EMPTY_TIMELINE, items: working({ waitingOn }) }, [
      event("turn_finished", { turn_id: "t1", status: "done", duration_ms: 10, usage: null, error: null }),
    ]).items;
    rerender(<ThreadOverview sessionId="s1" updatedMs={3} folder="/repo" workspaceId={null} items={over} running={false}
      floating={false} maxHeight={600} onHide={onHide} onNavigate={onNavigate} />);
    expect(screen.queryByTestId("thread-overview-tasks")).toBeNull();
  });

  it("lists the web links the agent named with their written-out URLs, newest first, and opens one", async () => {
    show(working({ answers: [
      "The docs are at https://example.com/docs/getting-started and [GitHub](https://github.com/Dodaios/Dodaios).",
      "Preview: [the preview build](https://preview.example.com/app) and `http://localhost:5173`.",
    ] }));
    expect(screen.getByTestId("thread-overview-links").textContent).toContain("Links4");
    const rows = screen.getAllByTestId("thread-overview-link");
    expect(rows.map((row) => row.textContent)).toEqual([
      "localhost:5173",
      "the preview buildpreview.example.com/app",
      "example.com/docs/getting-started",
      "github.com/Dodaios/Dodaios",
    ]);
    fireEvent.click(rows[1]);
    expect(mocks.openLink).toHaveBeenCalledWith("https://preview.example.com/app");
    expect(onNavigate).toHaveBeenCalledTimes(1);
  });

  it("does not name a listed pull request a second time as a link, and folds a long list", async () => {
    mocks.github.status = github();
    const others = [1, 2, 3, 4, 5].map((n) => `https://example.com/page-${n}`).join(" ");
    show(working({ answers: [`Opened https://github.com/owner/repo/pull/7 and [its files](https://github.com/owner/repo/pull/7/files). ${others}`] }));
    expect(screen.getAllByTestId("thread-overview-link")).toHaveLength(OVERVIEW_LINKS_SHOWN);
    fireEvent.click(screen.getByTestId("thread-overview-links-more"));
    const rows = screen.getAllByTestId("thread-overview-link").map((row) => row.textContent);
    expect(rows).toHaveLength(5);
    expect(rows.join(" ")).not.toContain("pull");
  });

  it("shows the agent's to-do list while entries are open, with the step it is on", async () => {
    const todos = [
      { content: "Read the test", status: "completed" },
      { content: "Fix the login", status: "in_progress", activeForm: "Fixing the login" },
      { content: "Run the tests", status: "pending" },
    ];
    show(thread([], todos));
    const plan = screen.getByTestId("thread-overview-plan");
    expect(plan.textContent).toContain("1 of 3");
    expect(screen.getByTestId("thread-overview-plan-open").textContent).toContain("Fixing the login");
    fireEvent.click(screen.getByTestId("thread-overview-plan-open"));
    expect(plan.textContent).toContain("Run the tests");
    fireEvent.click(screen.getByTestId("thread-overview-plan-less"));
    expect(plan.textContent).not.toContain("Run the tests");
  });

  it("drops a to-do list the agent finished", async () => {
    show(thread([], [{ content: "Read the test", status: "completed" }]));
    expect(screen.queryByTestId("thread-overview-plan")).toBeNull();
  });

  it("folds away from its own button and says whether it lies over the conversation", async () => {
    const { rerender } = show();
    expect(screen.getByTestId("thread-overview").getAttribute("data-floating")).toBeNull();
    fireEvent.click(screen.getByTestId("thread-overview-hide"));
    expect(onHide).toHaveBeenCalledTimes(1);
    rerender(<ThreadOverview sessionId="s1" updatedMs={2} folder="/repo" workspaceId={null} items={[]} running={false}
      floating maxHeight={600} onHide={onHide} onNavigate={onNavigate} />);
    expect(screen.getByTestId("thread-overview").getAttribute("data-floating")).toBe("true");
  });
});
