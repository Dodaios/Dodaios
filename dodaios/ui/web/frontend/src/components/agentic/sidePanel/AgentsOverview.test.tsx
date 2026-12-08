import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentChatSession } from "@/lib/agentChatApi";
import type { IdeProject, TerminalRecap, WorkspacePaneRow } from "@/lib/agenticIdeApi";
import type { GitHubTarget, SessionGitHubStatus } from "../useSessionGitHub";
import type { AgentSearchRequest, AgentSearchResponse } from "./agentSearch";

// What GitHub says about each thread (`thread:<id>`) and pane (`<workspace>/<pane>`).
const github = { statuses: {} as Record<string, unknown>, quiet: [] as string[] };
const opened = { urls: [] as string[] };

let AgentsOverview: typeof import("./AgentsOverview").AgentsOverview;
let useIdeChatStore: typeof import("@/store/ideChat").useIdeChatStore;
let useIdeProjectsStore: typeof import("@/store/ideProjects").useIdeProjectsStore;
let useIdeSidePanelStore: typeof import("@/store/ideSidePanel").useIdeSidePanelStore;
let useIdeThreadsStore: typeof import("@/store/ideThreads").useIdeThreadsStore;
let usePaneRecapsStore: typeof import("@/store/paneRecaps").usePaneRecapsStore;
let usePaneReviewsStore: typeof import("@/store/paneReviews").usePaneReviewsStore;
let resetWorkspacePanesPoll: typeof import("@/store/workspacePanes").resetWorkspacePanesPoll;
let useWorkspacePanesStore: typeof import("@/store/workspacePanes").useWorkspacePanesStore;
let useThreadChatStore: typeof import("../threads/threadModel").useThreadChatStore;
let useI18nStore: typeof import("@/i18n").useI18nStore;

beforeAll(async () => {
  localStorage.clear();
  vi.resetModules();
  vi.doMock("../useSessionGitHub", async (original) => {
    const actual = await original<typeof import("../useSessionGitHub")>();
    const name = (target: Pick<GitHubTarget, "key" | "pane">) =>
      target.key.startsWith("thread:") ? target.key : `${target.key}/${target.pane}`;
    const reading = (target: Pick<GitHubTarget, "key" | "pane">) => ({
      status: (github.statuses[name(target)] ?? null) as SessionGitHubStatus | null,
      pending: false, answered: name(target) in github.statuses, readAt: 5_000,
    });
    return {
      ...actual,
      peekGitHubReading: reading,
      useGitHubReadings: (targets: GitHubTarget[]) => {
        github.quiet = targets.filter((target) => target.quiet).map(name);
        return new Map(targets.map((target) => [actual.gitHubTargetId(target), reading(target)]));
      },
    };
  });

  // The 3D scene needs a GPU; the board's half of the contract is what it hands over.
  vi.doMock("./sim/AgentSimulation", () => ({
    default: ({ agents, selectedId, onOpen, columnNames }: {
      agents: { id: string; agent: string; agentLabel: string; place: string; activity: string; stateLabel: string }[];
      selectedId: string | null;
      onOpen: (id: string) => void;
      columnNames: Record<string, string>;
    }) => (
      <ul data-testid="sim-stub" data-selected={selectedId ?? ""} data-columns={Object.values(columnNames).join("|")}>
        {agents.map((agent) => (
          <li key={agent.id} data-figure={agent.id} data-agent={agent.agent} data-place={agent.place}
            data-activity={agent.activity} onClick={() => onOpen(agent.id)}>
            {agent.agentLabel}: {agent.stateLabel}
          </li>
        ))}
      </ul>
    ),
  }));

  vi.doMock("./browser/ideBrowserLinks", () => ({
    openLinkInIdeBrowser: async (url: string) => { opened.urls.push(url); return true; },
  }));

  ({ AgentsOverview } = await import("./AgentsOverview"));
  ({ useIdeChatStore } = await import("@/store/ideChat"));
  ({ useIdeProjectsStore } = await import("@/store/ideProjects"));
  ({ useIdeSidePanelStore } = await import("@/store/ideSidePanel"));
  ({ useIdeThreadsStore } = await import("@/store/ideThreads"));
  ({ usePaneRecapsStore } = await import("@/store/paneRecaps"));
  ({ usePaneReviewsStore } = await import("@/store/paneReviews"));
  ({ resetWorkspacePanesPoll, useWorkspacePanesStore } = await import("@/store/workspacePanes"));
  ({ useThreadChatStore } = await import("../threads/threadModel"));
  ({ useI18nStore } = await import("@/i18n"));
});

afterAll(() => {
  vi.doUnmock("../useSessionGitHub");
  vi.doUnmock("./sim/AgentSimulation");
  vi.doUnmock("./browser/ideBrowserLinks");
  vi.resetModules();
});

function pane(name: string, workspaceId: string, overrides: Partial<WorkspacePaneRow> = {}): WorkspacePaneRow {
  return {
    workspace_id: workspaceId,
    workspace_name: workspaceId,
    folder: "/code/app",
    workspace_active: workspaceId === "w1",
    key: name,
    history_id: `${name}@${workspaceId}`,
    name,
    agent: "claude",
    display_name: "Claude Code",
    accepts_prompts: true,
    status: "live",
    exit_code: null,
    activity: "working",
    activity_since: 0,
    worked: true,
    started_at: 1,
    last_output_at: 2,
    last_prompt: "",
    last_prompt_at: null,
    recap: "",
    has_resume: false,
    readable: true,
    account: null,
    account_label: null,
    archived: false,
    ...overrides,
  };
}

function thread(id: string, overrides: Partial<AgentChatSession> = {}): AgentChatSession {
  return {
    session_id: id,
    title: `Thread ${id}`,
    provider: "claude-code",
    model: "",
    effort: "",
    cwd: "/code/app",
    permission_mode: "",
    surface: "agent",
    vendor_session: null,
    created_ms: 1_000,
    updated_ms: 1_000,
    last_message_ms: 1_000,
    message_count: 2,
    preview: "",
    running: false,
    ...overrides,
  };
}

function request(number: number, overrides: Partial<SessionGitHubStatus> = {}): SessionGitHubStatus {
  return {
    repo: "owner/repo", branch: `feat/${number}`, url: `https://github.com/owner/repo/pull/${number}`,
    owned: true, published: true, available: true, reason: "", fetched_at: 1, state: "open", number,
    title: `Change ${number}`, additions: 12, deletions: 3,
    ci_stale: false, merge_status: "blocked", review: "",
    ci: { state: "success", url: "", total: 1, passed: 1, failed: 0, pending: 0, running: 0, names: [], commit: "" },
    ...overrides,
  };
}

const project = (id: string, path: string, workspaces: string[]): IdeProject => ({
  id, name: id === "p1" ? "App" : "Blog", path, pinned: false, archived: false, scratch: false,
  workspaces: workspaces.map((workspace) => ({ id: workspace, name: workspace, folder: path, status: "open" })),
} as unknown as IdeProject);

const setThreads = (sessions: AgentChatSession[]) => act(() => useThreadChatStore.setState({ sessions }));

beforeEach(() => {
  localStorage.clear();
  useI18nStore.getState().setUi("en", { push: false });
  github.statuses = {};
  github.quiet = [];
  opened.urls = [];
  resetWorkspacePanesPoll();
  useIdeSidePanelStore.setState({ spotlight: null });
  usePaneReviewsStore.setState({ reviewed: {} });
  usePaneRecapsStore.setState({ workspaceId: null, byName: {}, load: async () => {} });
  useWorkspacePanesStore.setState({ panes: [], activeId: "w1", loaded: true, load: async () => {} });
  useIdeProjectsStore.setState({
    projects: [project("p1", "/code/app", ["w1", "w2"]), project("p2", "/code/blog", ["w3"])],
    activeWorkspaceId: "w1",
    pendingWorkspaceId: null,
    refreshRequest: null,
    action: null,
  });
  useIdeThreadsStore.setState({
    layout: "threads", selection: { projectId: "p1", sessionId: null }, pane: null, projectOf: {}, seen: {}, archived: {}, split: [], mainAt: 0,
  });
  useThreadChatStore.setState({
    sessions: [],
    activeSessionId: null,
    catalog: { providers: [{ id: "claude-code", agent: "claude", label: "Claude Code" }] } as never,
    catalogStale: false,
    loadCatalog: async () => {},
    loadSessions: async () => {},
  });
  useIdeChatStore.setState({
    paneRequest: null,
    stagedPane: null,
    workspaces: [],
    agents: [],
    terminalRequest: null,
    newChatRequest: null,
    workspaceRequest: null,
    sessionRequest: null,
    addWorkspaceRequest: null,
  });
});

afterEach(cleanup);

const column = (id: string) => screen.getByTestId(`ide-agents-column-${id}`);
const cards = (root: ParentNode = document) =>
  Array.from(root.querySelectorAll<HTMLElement>('[data-testid="ide-agent-card"]'));
const idsIn = (id: string) => cards(column(id)).map((card) => card.getAttribute("data-item"));
const cardOf = (item: string) => document.querySelector<HTMLElement>(`[data-item="${item}"]`)!;
const open = (item: string) => fireEvent.click(cardOf(item).querySelector('[data-testid="ide-agent-title"]')!);

describe("AgentsOverview board", () => {
  it("stands each thread in the column of what it does right now", () => {
    useThreadChatStore.setState({ sessions: [
      thread("works", { running: true }),
      thread("waits", { running: true, waiting_on: ["Run the full test suite"] }),
      thread("checks"),
      thread("asks", { running: true, pending_questions: ["q1"] }),
      thread("stuck"),
      thread("plain"),
      thread("fresh", { updated_ms: Date.now() }),
      thread("merged"),
    ] });
    github.statuses = {
      // A pull request that can merge does not make an agent at work ready.
      "thread:works": request(10, { merge_status: "clean" }),
      "thread:checks": request(11, { ci: { ...request(1).ci, state: "running" } }),
      "thread:stuck": request(12, { merge_status: "dirty" }),
      "thread:fresh": request(13, { state: "merged" }),
      "thread:merged": request(14, { state: "merged" }),
    };
    render(<AgentsOverview />);
    expect(idsIn("building")).toEqual(["thread:works"]);
    expect(idsIn("waiting")).toEqual(["thread:waits", "thread:checks"]);
    expect(idsIn("needs")).toEqual(["thread:asks", "thread:stuck"]);
    expect(idsIn("ready")).toEqual(["thread:plain", "thread:fresh"]);
    expect(screen.getByTestId("ide-agents-column-count-waiting").textContent).toBe("2");
    expect(column("needs").getAttribute("aria-label")).toBe("Needs you");
    const order = Array.from(document.querySelectorAll("section[data-testid^='ide-agents-column-']"))
      .map((node) => node.getAttribute("data-testid"));
    expect(order).toEqual([
      "ide-agents-column-building", "ide-agents-column-waiting", "ide-agents-column-needs", "ide-agents-column-ready",
    ]);
    // Work merged long ago is out of the columns, folded at the foot.
    expect(cardOf("thread:merged")).toBeNull();
    expect(screen.getByTestId("ide-agents-finished").textContent).toContain("1");
    fireEvent.click(screen.getByTestId("ide-agents-finished"));
    expect(cards(screen.getByTestId("ide-agents-finished-list")).map((card) => card.getAttribute("data-item"))).toEqual(["thread:merged"]);
    expect(cardOf("thread:merged").querySelector('[data-testid="ide-agent-state"]')?.textContent).toBe("Merged");
  });

  it("shows the agent's mark, the goal, where the work lives and the state on a card", () => {
    useThreadChatStore.setState({ sessions: [
      thread("a", { title: "Fix the login flow", running: true, cwd: "/code/app/.worktrees/login" }),
      thread("b", { title: "Rename the label" }),
    ] });
    github.statuses = {
      "thread:a": request(0, { state: "branch", number: null, branch: "fix/login" }),
      "thread:b": request(21, { others: [request(20, { state: "merged" })] }),
    };
    render(<AgentsOverview />);
    const a = cardOf("thread:a");
    expect(a.querySelector('[data-testid="ide-agent-title"]')?.textContent).toBe("Fix the login flow");
    expect(a.querySelector('[data-testid="agent-mark-claude"]')).not.toBeNull();
    expect(a.querySelector('[data-testid="ide-agent-branch"]')?.textContent).toBe("fix/login");
    expect(a.querySelector('[data-testid="ide-agent-state"]')?.textContent).toBe("Working");
    expect(a.getAttribute("data-activity")).toBe("working");
    // With pull requests the card names them instead of the branch, the open one first.
    const b = cardOf("thread:b");
    expect(b.querySelector('[data-testid="ide-agent-branch"]')).toBeNull();
    expect(Array.from(b.querySelectorAll('[data-testid^="ide-agent-pr-"]')).map((chip) => chip.textContent)).toEqual(["#21", "#20"]);
    expect(b.querySelector('[data-testid="ide-agent-state"]')?.textContent).toBe("Pull request open");
  });

  it("names the worktree while GitHub knows no branch", () => {
    useThreadChatStore.setState({ sessions: [thread("a", { cwd: "/code/app/.worktrees/login" })] });
    render(<AgentsOverview />);
    expect(cardOf("thread:a").querySelector('[data-testid="ide-agent-branch"]')?.textContent).toBe("login");
  });

  it("opens a pull request from its chip without opening the thread", () => {
    useThreadChatStore.setState({ sessions: [thread("a")] });
    github.statuses = { "thread:a": request(21) };
    render(<AgentsOverview />);
    fireEvent.click(screen.getByTestId("ide-agent-pr-21"));
    expect(opened.urls).toEqual(["https://github.com/owner/repo/pull/21"]);
    expect(useIdeThreadsStore.getState().selection.sessionId).toBeNull();
  });

  it("opens the thread of a clicked card in the thread layout", () => {
    useIdeThreadsStore.setState({ layout: "grid" });
    useThreadChatStore.setState({ sessions: [thread("a")] });
    render(<AgentsOverview />);
    open("thread:a");
    expect(useIdeThreadsStore.getState().layout).toBe("threads");
    expect(useIdeThreadsStore.getState().selection).toMatchObject({ projectId: "p1", sessionId: "a" });
    expect(cardOf("thread:a").querySelector('[data-testid="ide-agent-title"]')?.getAttribute("aria-current")).toBe("true");
  });

  it("says what a waiting agent waits for", () => {
    useThreadChatStore.setState({ sessions: [
      thread("one", { running: true, waiting_on: ["Run the full test suite"] }),
      thread("two", { running: true, waiting_on: ["Build the bundle", "git push"] }),
      // A turn that is over waits for nothing, whatever an older reading said.
      thread("over", { waiting_on: ["Build the bundle"] }),
    ] });
    render(<AgentsOverview />);
    const state = (item: string) => cardOf(item).querySelector('[data-testid="ide-agent-state"]')!;
    expect(state("thread:one").textContent).toBe("Waiting: Run the full test suite");
    expect(state("thread:one").getAttribute("data-tone")).toBe("waiting");
    expect(cardOf("thread:one").getAttribute("data-activity")).toBe("waiting");
    expect(state("thread:two").textContent).toBe("Waiting for 2 tasks");
    expect(state("thread:two").getAttribute("title")).toBe("Build the bundle\ngit push");
    expect(idsIn("ready")).toEqual(["thread:over"]);
  });

  it("puts everything that needs the person under Needs you, with the reason", () => {
    const now = Date.now();
    useThreadChatStore.setState({ sessions: [
      thread("question", { running: true, pending_questions: ["q1"], waiting_on: ["git push"] }),
      thread("approval", { running: true, pending_approvals: ["a1"] }),
      thread("access", { running: true, needs: "credential" }),
      thread("left", { needs: "question" }),
      thread("reply", { needs: "reply", outcome: "done" }),
      thread("plan", { needs: "plan", outcome: "done" }),
      thread("failed", { needs: "failed", outcome: "error", updated_ms: now }),
    ] });
    render(<AgentsOverview />);
    const words = Object.fromEntries(cards(column("needs")).map((card) =>
      [card.getAttribute("data-item"), card.querySelector('[data-testid="ide-agent-state"]')?.textContent]));
    expect(words).toEqual({
      "thread:question": "Needs your answer",
      "thread:approval": "Needs your approval",
      "thread:access": "Needs access",
      "thread:left": "Needs your answer",
      "thread:reply": "Needs your answer",
      "thread:plan": "Plan to review",
      "thread:failed": "Failed",
    });
    // What the agent still holds open cannot be archived; what its last turn left behind can.
    expect(cardOf("thread:question").querySelector('[data-testid="ide-agent-archive"]')).toBeNull();
    expect(cardOf("thread:failed").querySelector('[data-testid="ide-agent-archive"]')).not.toBeNull();
    expect(cardOf("thread:reply").querySelector('[data-testid="ide-agent-archive"]')).not.toBeNull();
  });

  it("says how a resting thread's last turn ended", () => {
    useThreadChatStore.setState({ sessions: [
      thread("done", { outcome: "done" }), thread("stopped", { outcome: "cancelled" }), thread("new"),
    ] });
    render(<AgentsOverview />);
    const words = cards(column("ready")).map((card) => card.querySelector('[data-testid="ide-agent-state"]')?.textContent);
    expect(words).toEqual(["Done", "Stopped", "Idle"]);
  });

  it("marks a thread with a reply nobody has read", () => {
    useIdeThreadsStore.setState({ seen: { a: 500 } });
    useThreadChatStore.setState({ sessions: [thread("a", { updated_ms: 900 })] });
    render(<AgentsOverview />);
    const state = cardOf("thread:a").querySelector('[data-testid="ide-agent-state"]')!;
    expect(state.textContent).toBe("New reply");
    expect(state.getAttribute("data-tone")).toBe("ready");
  });

  it("leaves out archived threads and team members, and archives from the card", () => {
    useIdeThreadsStore.setState({ archived: { gone: 1 } });
    useThreadChatStore.setState({ sessions: [thread("gone"), thread("member", { team_id: "t1" }), thread("kept"), thread("busy", { running: true })] });
    render(<AgentsOverview />);
    expect(idsIn("building")).toEqual(["thread:busy"]);
    expect(idsIn("ready")).toEqual(["thread:kept"]);
    // A thread at work stays in sight: it has no archive action.
    expect(cardOf("thread:busy").querySelector('[data-testid="ide-agent-archive"]')).toBeNull();
    fireEvent.click(cardOf("thread:kept").querySelector('[data-testid="ide-agent-archive"]')!);
    expect("kept" in useIdeThreadsStore.getState().archived).toBe(true);
    expect(cardOf("thread:kept")).toBeNull();
  });

  it("starts with the newest threads and shows the older ones on request", () => {
    const many = Array.from({ length: 45 }, (_, index) => thread(`t${index}`, { last_message_ms: 10_000 - index }));
    // An old thread that still works is never left out.
    many[44] = thread("t44", { last_message_ms: 1, running: true });
    // Neither is one whose last turn left a plan to decide on.
    many[43] = thread("t43", { last_message_ms: 2, needs: "plan" });
    useThreadChatStore.setState({ sessions: many });
    render(<AgentsOverview />);
    expect(cards()).toHaveLength(42);
    expect(cardOf("thread:t44")).not.toBeNull();
    expect(cardOf("thread:t43")).not.toBeNull();
    expect(screen.getByTestId("ide-agents-scope-count-project").textContent).toBe("45");
    fireEvent.click(screen.getByTestId("ide-agents-older"));
    expect(cards()).toHaveLength(45);
    expect(screen.queryByTestId("ide-agents-older")).toBeNull();
  });

  it("stops asking GitHub about a resting thread whose pull requests are finished", () => {
    useThreadChatStore.setState({ sessions: [
      thread("merged", { updated_ms: 1_000 }),
      thread("open", { updated_ms: 1_000 }),
      thread("moved", { updated_ms: 9_000 }),
    ] });
    github.statuses = {
      "thread:merged": request(1, { state: "merged" }),
      "thread:open": request(2),
      "thread:moved": request(3, { state: "merged" }),
    };
    render(<AgentsOverview />);
    expect(github.quiet).toEqual(["thread:merged"]);
  });

  it("lists the project in view by default and every project on request", () => {
    useThreadChatStore.setState({ sessions: [thread("app"), thread("blog", { cwd: "/code/blog" }), thread("elsewhere", { cwd: "/tmp/x" })] });
    const { unmount } = render(<AgentsOverview />);
    expect(screen.getByTestId("ide-agents-scope-project").getAttribute("aria-checked")).toBe("true");
    expect(cards().map((card) => card.getAttribute("data-item"))).toEqual(["thread:app"]);
    expect(cardOf("thread:app").querySelector('[data-testid="ide-agent-project"]')).toBeNull();
    expect(screen.getByTestId("ide-agents-scope-count-project").textContent).toBe("1");
    expect(screen.getByTestId("ide-agents-scope-count-all").textContent).toBe("2");

    fireEvent.click(screen.getByTestId("ide-agents-scope-all"));
    expect(cards().map((card) => card.getAttribute("data-item")).sort()).toEqual(["thread:app", "thread:blog"]);
    expect(cardOf("thread:blog").querySelector('[data-testid="ide-agent-project"]')?.textContent).toBe("Blog");
    unmount();

    render(<AgentsOverview />);
    expect(screen.getByTestId("ide-agents-scope-all").getAttribute("aria-checked")).toBe("true");
    expect(cards()).toHaveLength(2);
  });

  it("follows the project of the open thread, and the front workspace's in the grid", () => {
    useThreadChatStore.setState({ sessions: [thread("app"), thread("blog", { cwd: "/code/blog" })] });
    useIdeThreadsStore.setState({ selection: { projectId: "p2", sessionId: null } });
    const { rerender } = render(<AgentsOverview />);
    expect(cards().map((card) => card.getAttribute("data-item"))).toEqual(["thread:blog"]);
    act(() => useIdeThreadsStore.setState({ layout: "grid" }));
    rerender(<AgentsOverview />);
    expect(cards().map((card) => card.getAttribute("data-item"))).toEqual(["thread:app"]);
  });

  it("starts a new thread in the project in view", () => {
    useIdeThreadsStore.setState({ layout: "grid", selection: { projectId: "p1", sessionId: "x" } });
    render(<AgentsOverview />);
    fireEvent.click(screen.getByTestId("ide-agents-new-thread"));
    expect(useIdeThreadsStore.getState().layout).toBe("threads");
    expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: null });
  });

  it("asks for a project when none is known", () => {
    useIdeProjectsStore.setState({ projects: [], activeWorkspaceId: null });
    render(<AgentsOverview />);
    expect(screen.getByTestId("ide-workspace-agents").textContent).toContain("Open a project");
    expect(screen.queryByTestId("ide-agents-board")).toBeNull();
  });

  it("shows a loading state before the first answer", () => {
    useWorkspacePanesStore.setState({ panes: [], loaded: false });
    render(<AgentsOverview />);
    expect(screen.getByTestId("ide-agents-loading")).toBeTruthy();
    setThreads([thread("a")]);
    expect(screen.queryByTestId("ide-agents-loading")).toBeNull();
  });
});

describe("AgentsOverview terminal agents", () => {
  beforeEach(() => {
    useWorkspacePanesStore.setState({
      panes: [
        pane("T1", "w1", { activity: "working" }),
        pane("T2", "w1", { activity: "asking", agent: "codex", display_name: "Codex" }),
        pane("T3", "w1", { activity: "waiting", agent: "opencode", display_name: "opencode" }),
        pane("T1", "w3", { activity: "working", folder: "/code/blog" }),
        pane("S1", "w1", { agent: "shell" }),
        pane("T9", "w1", { archived: true }),
      ],
    });
  });

  it("lists the project's terminal agents as cards beside its threads", () => {
    usePaneRecapsStore.setState({
      workspaceId: "w1",
      byName: { T2: { recap: "Login flow — flaky tests", source: "model" } as TerminalRecap },
    });
    useThreadChatStore.setState({ sessions: [thread("a", { last_message_ms: 1 })] });
    github.statuses = { "w1/T1": request(31, { merge_status: "clean" }) };
    render(<AgentsOverview />);
    // Shells, archived panes and other projects are left out.
    expect(idsIn("building")).toEqual(["pane:T1@w1"]);
    expect(idsIn("waiting")).toEqual([]);
    expect(idsIn("needs")).toEqual(["pane:T2@w1"]);
    expect(idsIn("ready")).toEqual(["pane:T3@w1", "thread:a"]);
    const t2 = cardOf("pane:T2@w1");
    expect(t2.querySelector('[data-testid="ide-agent-title"]')?.textContent).toBe("Login flow — flaky tests");
    expect(t2.querySelector('[data-testid="agent-mark-codex"]')).not.toBeNull();
    expect(t2.querySelector('[data-testid="ide-agent-terminal"]')?.textContent).toBe("w1 · T2");
    expect(t2.querySelector('[data-testid="ide-agent-state"]')?.textContent).toBe("Needs input");
    expect(cardOf("pane:T1@w1").querySelector('[data-testid="ide-agent-state"]')?.textContent).toBe("Working");
  });

  it("stands a terminal that waits for its own tasks or a long command under Waiting", () => {
    useWorkspacePanesStore.setState({ panes: [
      pane("T1", "w1", { activity: "working", waiting_on: ["npm run build"] }),
      pane("T2", "w1", { activity: "waiting", waiting_on: ["Watch the merge queue"] }),
      // A question counts for more than what still runs beside it.
      pane("T3", "w1", { activity: "asking", waiting_on: ["Watch the merge queue"] }),
    ] });
    render(<AgentsOverview />);
    expect(idsIn("waiting").sort()).toEqual(["pane:T1@w1", "pane:T2@w1"]);
    expect(idsIn("needs")).toEqual(["pane:T3@w1"]);
    expect(cardOf("pane:T2@w1").querySelector('[data-testid="ide-agent-state"]')?.textContent).toBe("Waiting: Watch the merge queue");
  });

  it("opens a clicked terminal where the thread is, without leaving the thread layout", () => {
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "a" } });
    useThreadChatStore.setState({ sessions: [thread("a", { last_message_ms: 1 })] });
    render(<AgentsOverview />);
    const current = () => cards().filter((card) => card.querySelector('[aria-current="true"]')).map((card) => card.getAttribute("data-item"));
    expect(current()).toEqual(["thread:a"]);
    for (const name of ["T1", "T2", "T3"]) {
      const before = cards().map((card) => card.getAttribute("data-item"));
      open(`pane:${name}@w1`);
      expect(useIdeThreadsStore.getState().layout).toBe("threads");
      expect(useIdeThreadsStore.getState().pane).toEqual({ historyId: `${name}@w1`, workspaceId: "w1", name });
      expect(useIdeChatStore.getState().paneRequest).toBeNull();
      // One card is marked as open, and no card moved or disappeared.
      expect(current()).toEqual([`pane:${name}@w1`]);
      expect(cards().map((card) => card.getAttribute("data-item"))).toEqual(before);
    }
    open("thread:a");
    expect(useIdeThreadsStore.getState().pane).toBeNull();
    expect(current()).toEqual(["thread:a"]);
  });

  it("keeps every card in its place when one with news is clicked", () => {
    useWorkspacePanesStore.setState({ panes: [
      pane("T1", "w1", { activity: "waiting", last_output_at: 100 }),
      pane("T2", "w1", { activity: "waiting", last_output_at: 300, worked: false }),
    ] });
    useIdeThreadsStore.setState({ seen: { a: 500 } });
    useThreadChatStore.setState({ sessions: [thread("a", { updated_ms: 900, last_message_ms: 200_000 })] });
    render(<AgentsOverview />);
    const order = ["pane:T2@w1", "thread:a", "pane:T1@w1"];
    expect(idsIn("ready")).toEqual(order);
    open("pane:T1@w1");
    expect(idsIn("ready")).toEqual(order);
    open("thread:a");
    act(() => useIdeThreadsStore.getState().markSeen("a", 900));
    expect(idsIn("ready")).toEqual(order);
  });

  it("brings a clicked terminal forward in the grid and counts the click as a look", () => {
    useIdeThreadsStore.setState({ layout: "grid" });
    render(<AgentsOverview />);
    const state = () => cardOf("pane:T3@w1").querySelector('[data-testid="ide-agent-state"]')!;
    expect(state().getAttribute("data-tone")).toBe("ready");
    open("pane:T3@w1");
    expect(useIdeChatStore.getState().paneRequest).toMatchObject({ workspaceId: "w1", pane: "T3" });
    expect(useIdeSidePanelStore.getState().spotlight).toEqual({ workspaceId: "w1", pane: "T3" });
    expect(usePaneReviewsStore.getState().reviewed["T3@w1"]).toBeGreaterThan(0);
    expect(state().getAttribute("data-tone")).toBe("quiet");
  });

  it("marks the card whose terminal is spotlit, and a failed one red", () => {
    useIdeThreadsStore.setState({ layout: "grid" });
    useIdeSidePanelStore.setState({ spotlight: { workspaceId: "w1", pane: "T2" } });
    useWorkspacePanesStore.setState({
      // It never started, so it has no time of its own: it must not read as an old failure.
      panes: [pane("T1", "w1", { status: "error", activity: "", started_at: null, last_output_at: null }), pane("T2", "w1", { activity: "asking" })],
    });
    render(<AgentsOverview />);
    expect(cardOf("pane:T2@w1").querySelector('[data-testid="ide-agent-title"]')?.getAttribute("aria-current")).toBe("true");
    expect(cardOf("pane:T1@w1").querySelector('[data-testid="ide-agent-title"]')?.getAttribute("aria-current")).toBeNull();
    expect(cardOf("pane:T1@w1").querySelector('[data-testid="ide-agent-state"]')?.getAttribute("data-tone")).toBe("danger");
    expect(idsIn("needs")).toEqual(["pane:T2@w1", "pane:T1@w1"]);
  });

  it("lists the front workspace's folder while the projects are not known yet", () => {
    useIdeProjectsStore.setState({ projects: [] });
    render(<AgentsOverview />);
    expect(cards().map((card) => card.getAttribute("data-pane")).sort()).toEqual(["T1", "T2", "T3"]);
  });

  it("asks before it stops every agent", () => {
    render(<AgentsOverview />);
    fireEvent.click(screen.getByTestId("ide-agents-stop-all"));
    expect(screen.getByTestId("ide-agents-stop-confirm")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByTestId("ide-agents-stop-confirm")).toBeNull();
  });
});

describe("AgentsOverview hybrid search", () => {
  class SearchWorker {
    static latest: SearchWorker;
    messages: AgentSearchRequest[] = [];
    onmessage: ((event: MessageEvent<AgentSearchResponse>) => void) | null = null;
    constructor() { SearchWorker.latest = this; }
    postMessage(message: AgentSearchRequest) { this.messages.push(message); }
    terminate() {}
    reply(response: Omit<AgentSearchResponse, "id"> & { matches?: { id: string; score: number }[] }) {
      this.onmessage?.({ data: { ...response, id: this.messages.at(-1)!.id } } as MessageEvent<AgentSearchResponse>);
    }
  }
  beforeEach(() => {
    SearchWorker.latest = undefined as unknown as SearchWorker;
    vi.useRealTimers();
    vi.useFakeTimers();
    vi.stubGlobal("Worker", SearchWorker);
    useWorkspacePanesStore.setState({ panes: [
      pane("T1", "w1", { recap: "Login", last_prompt: "Renew tokens", activity: "working" }),
      pane("T2", "w1", { recap: "Plugin auth", activity: "waiting" }),
      pane("T1", "w3", { recap: "External login", folder: "/code/blog" }),
    ] });
  });
  afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });
  const search = () => {
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "fix expired sign-ins" } });
    act(() => vi.advanceTimersByTime(300));
    return SearchWorker.latest;
  };

  it("shows keyword and typo hits immediately, in threads and terminals alike", () => {
    useWorkspacePanesStore.setState({ panes: [pane("T1", "w1", { recap: "OAuth reconnect" })] });
    useThreadChatStore.setState({ sessions: [thread("a", { title: "Security audit" })] });
    render(<AgentsOverview />);
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "OAuth" } });
    expect(cards().map((card) => card.getAttribute("data-item"))).toEqual(["pane:T1@w1"]);
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "securty" } });
    expect(cards().map((card) => card.getAttribute("data-item"))).toEqual(["thread:a"]);
    expect(screen.queryByTestId("ide-agents-board")).toBeNull();
  });

  it("keeps concrete results visible when related tasks are loading or unavailable", () => {
    useWorkspacePanesStore.setState({ panes: [pane("T1", "w1", { recap: "Renew expired logins" })] });
    render(<AgentsOverview />);
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "expired logins" } });
    expect(cards()).toHaveLength(1);
    act(() => vi.advanceTimersByTime(300));
    act(() => SearchWorker.latest.reply({ type: "loading" }));
    expect(cards()).toHaveLength(1);
    act(() => SearchWorker.latest.reply({ type: "error" }));
    expect(cards()).toHaveLength(1);
    expect(screen.getByRole("status").textContent).toContain("Word search still works");
    open("pane:T1@w1");
    expect(useIdeThreadsStore.getState().pane).toMatchObject({ workspaceId: "w1", name: "T1" });
  });

  it("searches task text within the chosen scope and ranks the best match first", () => {
    useThreadChatStore.setState({ sessions: [thread("a", { title: "Sign-in expiry", preview: "Tokens run out early" })] });
    render(<AgentsOverview />);
    const worker = search();
    expect(worker.messages.at(-1)).toMatchObject({ documents: [
      { id: "pane:T1@w1", texts: ["Login", "Renew tokens"] },
      { id: "pane:T2@w1", texts: ["Plugin auth"] },
      { id: "thread:a", texts: ["Sign-in expiry", "Tokens run out early"] },
    ] });
    act(() => worker.reply({ type: "result", matches: [
      { id: "thread:a", score: 0.9 }, { id: "pane:T2@w1", score: 0.8 }, { id: "pane:T1@w1", score: 0.7 },
    ] }));
    expect(cards().map((card) => card.getAttribute("data-item"))).toEqual(["thread:a", "pane:T2@w1", "pane:T1@w1"]);
    expect(screen.queryByTestId("ide-agents-column-building")).toBeNull();
  });

  it("shows no unrelated cards while loading, on no match, or on a failed search", () => {
    render(<AgentsOverview />);
    const worker = search();
    expect(cards()).toHaveLength(0);
    act(() => worker.reply({ type: "loading" }));
    expect(screen.getByRole("status").textContent).toContain("downloading");
    act(() => worker.reply({ type: "result", matches: [] }));
    expect(screen.getByRole("status").textContent).toBe("No matching agents.");
    expect(cards()).toHaveLength(0);
    act(() => worker.reply({ type: "error" }));
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    expect(cards()).toHaveLength(0);
  });

  it("restores the board with clear or Escape", () => {
    render(<AgentsOverview />);
    search();
    fireEvent.click(screen.getByRole("button", { name: "Clear search" }));
    expect(cards()).toHaveLength(2);
    search();
    fireEvent.keyDown(screen.getByRole("searchbox"), { key: "Escape" });
    expect(cards()).toHaveLength(2);
  });

  it("widens the search with the scope and still opens another project's terminal", () => {
    render(<AgentsOverview />);
    const worker = search();
    fireEvent.click(screen.getByTestId("ide-agents-scope-all"));
    act(() => vi.advanceTimersByTime(300));
    expect(worker.messages.at(-1)).toMatchObject({ documents: expect.arrayContaining([expect.objectContaining({ id: "pane:T1@w3" })]) });
    act(() => worker.reply({ type: "result", matches: [{ id: "pane:T1@w3", score: 0.9 }] }));
    open("pane:T1@w3");
    expect(useIdeThreadsStore.getState().pane).toMatchObject({ workspaceId: "w3", name: "T1" });
  });
});

describe("AgentsOverview simulation", () => {
  const figures = () => Array.from(document.querySelectorAll<HTMLElement>("[data-figure]"));
  const figure = (id: string) => document.querySelector<HTMLElement>(`[data-figure="${id}"]`)!;

  it("starts on the board and switches to the simulation, which it remembers", async () => {
    setThreads([thread("plain")]);
    const first = render(<AgentsOverview />);
    expect(screen.getByTestId("ide-agents-view-board").getAttribute("aria-checked")).toBe("true");
    expect(screen.queryByTestId("sim-stub")).toBeNull();
    fireEvent.click(screen.getByTestId("ide-agents-view-simulation"));
    expect(await screen.findByTestId("sim-stub")).toBeTruthy();
    expect(screen.queryByTestId("ide-agents-board")).toBeNull();
    first.unmount();
    render(<AgentsOverview />);
    expect(await screen.findByTestId("sim-stub")).toBeTruthy();
    expect(screen.getByTestId("ide-agents-view-simulation").getAttribute("aria-checked")).toBe("true");
  });

  it("hands every agent over with its mark, its station and what it is doing", async () => {
    localStorage.setItem("jarvis.agenticIde.agentsView.v1", "simulation");
    useWorkspacePanesStore.setState({ panes: [pane("T1", "w1", { agent: "codex", display_name: "Codex" })] });
    setThreads([
      thread("busy", { running: true }),
      thread("review"),
      thread("merged"),
    ]);
    github.statuses = {
      "thread:review": request(12, { review: "review_required" }),
      "thread:merged": request(14, { state: "merged" }),
    };
    render(<AgentsOverview />);
    await screen.findByTestId("sim-stub");
    expect(figures().map((node) => node.getAttribute("data-figure")).sort())
      .toEqual(["pane:T1@w1", "thread:busy", "thread:merged", "thread:review"]);
    expect(figure("thread:busy").getAttribute("data-agent")).toBe("claude");
    expect(figure("thread:busy").getAttribute("data-activity")).toBe("working");
    expect(figure("thread:busy").getAttribute("data-place")).toBe("building");
    expect(figure("thread:review").getAttribute("data-place")).toBe("waiting");
    expect(figure("thread:review").getAttribute("data-activity")).toBe("idle");
    // The path ends at Finished: merged work stays on the floor.
    expect(figure("thread:merged").getAttribute("data-place")).toBe("finished");
    expect(figure("pane:T1@w1").getAttribute("data-agent")).toBe("codex");
    expect(figure("pane:T1@w1").textContent).toContain("Codex");
    expect(screen.getByTestId("sim-stub").getAttribute("data-columns")?.split("|")).toHaveLength(5);
  });

  it("stands an agent that still works at Building, even when its pull request can merge", async () => {
    localStorage.setItem("jarvis.agenticIde.agentsView.v1", "simulation");
    setThreads([thread("busy", { running: true }), thread("done")]);
    github.statuses = {
      "thread:busy": request(21, { merge_status: "clean" }),
      "thread:done": request(22, { merge_status: "clean" }),
    };
    render(<AgentsOverview />);
    await screen.findByTestId("sim-stub");
    expect(figure("thread:busy").getAttribute("data-place")).toBe("building");
    expect(figure("thread:done").getAttribute("data-place")).toBe("ready");
  });

  it("keeps only the newest finished work on the floor", async () => {
    localStorage.setItem("jarvis.agenticIde.agentsView.v1", "simulation");
    const ids = Array.from({ length: 15 }, (_, index) => `m${index}`);
    setThreads(ids.map((id, index) => thread(id, { updated_ms: 1_000 + index, last_message_ms: 1_000 + index })));
    github.statuses = Object.fromEntries(ids.map((id, index) => [`thread:${id}`, request(100 + index, { state: "merged" })]));
    render(<AgentsOverview />);
    await screen.findByTestId("sim-stub");
    expect(figures()).toHaveLength(12);
    expect(figure("thread:m14")).toBeTruthy();
    expect(figure("thread:m0")).toBeNull();
    // A failure that was put away is not finished work.
    setThreads([thread("failed", { needs: "failed", outcome: "error" }), thread("m1")]);
    expect(figures().map((node) => node.getAttribute("data-figure"))).toEqual(["thread:m1"]);
  });

  it("opens the thread of a clicked figure, as a click on its card does", async () => {
    localStorage.setItem("jarvis.agenticIde.agentsView.v1", "simulation");
    useIdeThreadsStore.setState({ layout: "grid" });
    setThreads([thread("plain")]);
    render(<AgentsOverview />);
    await screen.findByTestId("sim-stub");
    fireEvent.click(figure("thread:plain"));
    expect(useIdeThreadsStore.getState().layout).toBe("threads");
    expect(useIdeThreadsStore.getState().selection.sessionId).toBe("plain");
    expect(screen.getByTestId("sim-stub").getAttribute("data-selected")).toBe("thread:plain");
  });
});
