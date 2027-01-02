import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { AgentChatSession } from "@/lib/agentChatApi";
import { isWindowPaused, resetWindowActivityForTests, type WindowActivityPayload } from "@/lib/windowActivity";
import { computersApi } from "@/lib/computersApi";
import type { IdeProject } from "@/lib/agenticIdeApi";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useThreadFlagsStore } from "@/store/threadFlags";
import { useThreadChatStore } from "./threadModel";

vi.mock("@/lib/teamThreadsApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/teamThreadsApi")>()),
  useTeamThreads: () => ({ data: [] }),
}));
vi.mock("../useSessionGitHub", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../useSessionGitHub")>()),
  useThreadGitHub: () => ({ status: null, pending: false }),
}));

import { ThreadTree } from "./ThreadTree";

const project = { id: "p1", path: "/work/app", name: "App", color: null, pinned: false, archived: false, scratch: false,
  created_at: 0, last_opened_at: 0, exists: true, chats: 0, workspaces: [] } as unknown as IdeProject;

const session = (id: string, title: string) => ({ session_id: id, title, provider: "claude", model: "", effort: "", cwd: project.path,
  permission_mode: "", vendor_session: null, created_ms: 0, updated_ms: Date.now() - 60_000,
  message_count: 1, preview: "" }) as AgentChatSession;

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  useThreadFlagsStore.setState({ flags: {}, names: {} });
  // The store holds the projects; the list reads them itself only while no view does.
  useIdeProjectsStore.setState({ projects: [project], activeWorkspaceId: null, viewLive: true });
  useIdeThreadsStore.setState({ layout: "threads", selection: { projectId: "p1", sessionId: null }, projectOf: {}, seen: {}, archived: {} });
  useThreadChatStore.setState({ sessions: [session("s1", "Fix login"), session("s2", "Ship docs")],
    loadSessions: vi.fn().mockResolvedValue(undefined), loadCatalog: vi.fn().mockResolvedValue(undefined) });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const flagMenu = (id: string) => {
  fireEvent.contextMenu(screen.getByTestId(`thread-row-${id}`));
  return screen.getByTestId("thread-flag-menu");
};

it("flags a thread from its right-click menu and names the flag on hover", () => {
  render(<ThreadTree />);
  expect(screen.queryByTestId("thread-flag-s1")).toBeNull();
  fireEvent.click(within(flagMenu("s1")).getByRole("menuitem", { name: "Important" }));
  const mark = screen.getByTestId("thread-flag-s1");
  expect(mark.getAttribute("data-flag")).toBe("red");
  expect(mark.getAttribute("title")).toBe("Important");
  // The menu closed; the other thread stays unflagged.
  expect(screen.queryByTestId("thread-flag-menu")).toBeNull();
  expect(screen.queryByTestId("thread-flag-s2")).toBeNull();
  expect(JSON.parse(localStorage.getItem("jarvis.agenticIde.threadFlags.v1") ?? "{}")).toEqual({ s1: "red" });
});

it("moves a thread to another flag, and the same flag again takes it off", () => {
  render(<ThreadTree />);
  fireEvent.click(within(flagMenu("s1")).getByRole("menuitem", { name: "Important" }));
  fireEvent.click(within(flagMenu("s1")).getByRole("menuitem", { name: "Later" }));
  expect(screen.getByTestId("thread-flag-s1").getAttribute("data-flag")).toBe("blue");
  fireEvent.click(within(flagMenu("s1")).getByRole("menuitem", { name: /Later/ }));
  expect(screen.queryByTestId("thread-flag-s1")).toBeNull();
});

it("gives each flag kind the person's own name, shown on every thread with it", () => {
  render(<ThreadTree />);
  fireEvent.click(within(flagMenu("s1")).getByRole("menuitem", { name: "Follow up" }));
  fireEvent.click(within(flagMenu("s2")).getByRole("menuitem", { name: "Follow up" }));
  fireEvent.click(within(flagMenu("s1")).getByRole("menuitem", { name: "Name flags…" }));
  fireEvent.change(screen.getByTestId("thread-flag-name-orange"), { target: { value: "  Waiting for review " } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(screen.getByTestId("thread-flag-s1").getAttribute("title")).toBe("Waiting for review");
  expect(screen.getByTestId("thread-flag-s2").getAttribute("title")).toBe("Waiting for review");
  // An empty name brings the default words back.
  fireEvent.click(within(flagMenu("s1")).getByRole("menuitem", { name: "Name flags…" }));
  fireEvent.change(screen.getByTestId("thread-flag-name-orange"), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(screen.getByTestId("thread-flag-s1").getAttribute("title")).toBe("Follow up");
});

it("marks a thread that runs in its provider's cloud at the right of its row, and only that one", () => {
  useThreadChatStore.setState({ sessions: [
    { ...session("s1", "Fix login"), computer_id: "cloud" },
    { ...session("s2", "Ship docs"), computer_id: "cloud:env_1", started_by: "jarvis" },
    { ...session("s3", "Local work"), computer_id: "" },
  ] });
  render(<ThreadTree />);
  // The mark sits among the row's right-hand marks, not on the agent logo.
  expect(screen.getByTestId("thread-cloud-s1").className).not.toContain("absolute");
  // A thread Dodaios opened in the cloud carries both marks.
  expect(screen.getByTestId("thread-cloud-s2")).toBeTruthy();
  expect(screen.getByTestId("thread-started-by-s2")).toBeTruthy();
  expect(screen.queryByTestId("thread-cloud-s3")).toBeNull();
});

it("marks a thread on another connected computer with the cloud mark and names that computer", async () => {
  vi.spyOn(computersApi, "list").mockResolvedValue([{ id: "c_srv", name: "Build server" }] as never);
  useThreadChatStore.setState({ sessions: [
    { ...session("s1", "Fix login"), computer_id: "c_srv" },
    { ...session("s2", "Ship docs"), computer_id: "c_gone" },
    { ...session("s3", "Local work"), computer_id: "" },
  ] });
  render(<ThreadTree />);
  // Not a link: the session has no web page to open, the row itself opens it.
  const mark = screen.getByTestId("thread-cloud-s1");
  expect(mark.tagName).toBe("SPAN");
  await waitFor(() => expect(mark.getAttribute("title")).toBe("Runs on Build server"));
  // A computer the list no longer knows still gets the mark.
  expect(screen.getByTestId("thread-cloud-s2").getAttribute("title")).toBe("Runs on another computer");
  expect(screen.queryByTestId("thread-cloud-s3")).toBeNull();
});

it("links the cloud mark to the session's page in its cloud's web app", () => {
  useThreadChatStore.setState({
    catalog: { providers: [
      { id: "claude", cloud: { label: "Claude Cloud", mode: "session", portal_url: "https://claude.ai/code",
        session_url_prefix: "https://claude.ai/code/" } },
      { id: "codex", cloud: { label: "Codex Cloud", mode: "task", portal_url: "https://chatgpt.com/codex",
        session_url_prefix: "https://chatgpt.com/codex/tasks/" } },
    ] } as never,
    sessions: [
      { ...session("s1", "Fix login"), computer_id: "cloud", vendor_session: "session_01ABC" },
      { ...session("s2", "Ship docs"), provider: "codex", computer_id: "cloud", vendor_session: "task_e_42" },
      // Not started yet: the cloud's home page.
      { ...session("s3", "New idea"), computer_id: "cloud" },
    ] });
  render(<ThreadTree />);
  expect(screen.getByTestId("thread-cloud-s1").getAttribute("href")).toBe("https://claude.ai/code/session_01ABC");
  expect(screen.getByTestId("thread-cloud-s1").getAttribute("title")).toBe("Open in Claude Cloud");
  expect(screen.getByTestId("thread-cloud-s2").getAttribute("href")).toBe("https://chatgpt.com/codex/tasks/task_e_42");
  expect(screen.getByTestId("thread-cloud-s3").getAttribute("href")).toBe("https://claude.ai/code");
  // The link stands outside the row's button: a click there never opens the thread.
  expect(screen.getByTestId("thread-cloud-s1").closest("button")).toBeNull();
});

it("marks forked threads on their agent logo in the sidebar and under Pinned", () => {
  useIdeThreadsStore.setState({ pinned: { s3: 1 } });
  useThreadChatStore.setState({ sessions: [
    session("s1", "Fix login"),
    { ...session("s2", "Fix login"), forked_from: "s1" },
    { ...session("s3", "Deleted source branch"), forked_from: "gone" },
  ] });
  render(<ThreadTree />);
  expect(screen.queryByTestId("thread-forked-s1")).toBeNull();
  const badge = screen.getByTestId("thread-forked-s2");
  expect(badge.getAttribute("title")).toBe("Forked from Fix login");
  expect(badge.getAttribute("aria-label")).toBe("Forked from Fix login");
  const pinnedBadge = screen.getByTestId("thread-pinned-forked-s3");
  expect(pinnedBadge.getAttribute("title")).toBe("Forked chat");
});

it("keeps visible progress moving and reconciles finished rows after focus loss", () => {
  vi.useFakeTimers();
  resetWindowActivityForTests();
  let send!: (payload: WindowActivityPayload) => void;
  vi.stubGlobal("dodaiosDesktop", {
    onWindowActivity(listener: typeof send) { send = listener; return () => {}; },
  });
  try {
    isWindowPaused();
    const rows = [session("s1", "Build"), session("s2", "Test")];
    const busy = rows.map((row) => ({ ...row, running: true, cli_title: row.title }));
    const loadSessions = vi.fn().mockResolvedValue(undefined);
    useThreadChatStore.setState({ sessions: busy, loadSessions });
    render(<ThreadTree />);
    const list = screen.getByTestId("sidebar-chat-list");
    expect(list.classList.contains("sidebar-chat-list")).toBe(true);
    const spinners = () => list.querySelectorAll('.animate-spin[data-status="running"]');
    const visible = () => document.documentElement.hasAttribute("data-window-visible");
    const blur = { visible: true, focused: false };
    send(blur);
    act(() => vi.advanceTimersByTime(2500));
    expect(isWindowPaused()).toBe(true);
    expect(visible()).toBe(true);
    expect(spinners()).toHaveLength(2);

    loadSessions.mockClear();
    send({ ...blur, minimized: true });
    act(() => vi.advanceTimersByTime(60_000));
    expect(visible()).toBe(false);
    expect(loadSessions).not.toHaveBeenCalled();

    send(blur);
    expect(visible()).toBe(true);
    expect(spinners()).toHaveLength(2);
    loadSessions.mockImplementationOnce(async () => {
      useThreadChatStore.setState({ sessions: [rows[0], busy[1]] });
    });
    act(() => vi.advanceTimersByTime(10_000));
    expect(loadSessions).toHaveBeenCalled();
    expect(spinners()).toHaveLength(1);
    act(() => useThreadChatStore.setState({ sessions: rows }));
    expect(spinners()).toHaveLength(0);
    loadSessions.mockClear();
    act(() => vi.advanceTimersByTime(60_000));
    expect(loadSessions).not.toHaveBeenCalled();
  } finally {
    cleanup();
    resetWindowActivityForTests();
    vi.useRealTimers();
  }
});
