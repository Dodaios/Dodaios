import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EMPTY_TIMELINE, reduceEvents } from "@/components/agentchat/reduce";
import type { AgentChatCatalog, AgentChatSession } from "@/lib/agentChatApi";
import type { IdeProject, WorkspacePaneRow } from "@/lib/agenticIdeApi";
import type { VoiceCall } from "@/lib/cliVoiceApi";
import { useEventStore } from "@/store/events";
import { useThreadSearchStore } from "@/store/threadSearch";
import { startCodingChat, startTeamChat } from "./startCodingChat";
import { useIdeChatStore } from "@/store/ideChat";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { THREAD_OVERVIEW_HIDDEN_KEY, useThreadOverviewStore } from "@/store/threadOverview";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useThreadSubagentsStore } from "@/store/threadSubagents";
import { useWorkspacePanesStore } from "@/store/workspacePanes";

vi.mock("./call/CallIndicators", () => ({ CallLight: () => null, CallBars: () => null }));
const api = vi.hoisted(() => ({
  fetchAgentChatCatalog: vi.fn(),
  fetchAgentConnections: vi.fn(),
  fetchProviderHealth: vi.fn(),
  fetchAgentChatSessions: vi.fn(),
  createAgentChatSession: vi.fn(),
  sendAgentChatMessage: vi.fn(),
  patchAgentChatSession: vi.fn(),
  switchAgentChatRunner: vi.fn(),
  searchAgentChatSessions: vi.fn(),
  sendQueuedNow: vi.fn(),
  editQueuedMessage: vi.fn(),
  discardQueuedMessage: vi.fn(),
  fetchAgentChatQueue: vi.fn(),
  fetchTypeahead: vi.fn(),
  dismissAside: vi.fn(),
}));
vi.mock("@/lib/agentChatApi", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/agentChatApi")>()), ...api }));
const teams = vi.hoisted(() => ({ rows: [] as unknown[] }));
vi.mock("@/lib/teamThreadsApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/teamThreadsApi")>()),
  useTeamThreads: () => ({ data: teams.rows }),
}));
vi.mock("@/lib/gitApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/gitApi")>()),
  inspectGit: vi.fn().mockResolvedValue({ is_repo: false, branches: [], changes: [], remotes: [] }),
  prepareGit: vi.fn(),
}));
vi.mock("@/lib/chatLibraryApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/chatLibraryApi")>()),
  fetchProjectLaunchers: vi.fn().mockResolvedValue({ file_manager: true, editors: [{ id: "code", label: "VS Code" }], remote_url: null, remote_label: null }),
}));

import { inspectGit, prepareGit } from "@/lib/gitApi";
// The model picker as it is, noting what the composer hands it.
const picker = vi.hoisted(() => ({ props: null as null | { lockedProvider: string | null; onPick: (provider: string, model: string) => void } }));
vi.mock("./ThreadPickers", async (importOriginal) => {
  const real = await importOriginal<typeof import("./ThreadPickers")>();
  return {
    ...real,
    AgentModelPicker: (props: Parameters<typeof real.AgentModelPicker>[0]) => {
      picker.props = props;
      return <real.AgentModelPicker {...props} />;
    },
  };
});

import { ThreadView } from "./ThreadView";
import { ProjectChatFrame, projectAt } from "./ProjectChat";
import { setProjectChatHost } from "@/store/threadActionsHost";
import { resetTypeaheadCache } from "@/components/agentchat/useComposerTypeahead";
import { ThreadTree } from "./ThreadTree";
import { rememberedSeat, rememberPick, setDraggedThread, useThreadChatStore } from "./threadModel";

class FakeSocket {
  static instances: FakeSocket[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((msg: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(readonly url: string) { FakeSocket.instances.push(this); }
  close() { /* the test drives frames by hand */ }
}

const CATALOG: AgentChatCatalog = {
  default_cwd: "/home",
  shell: "bash",
  selection: null,
  providers: [{
    id: "claude-api", label: "Anthropic Claude", family: "anthropic", runner: "claude-cli", agent: "claude",
    models_source: "curated", curated_models: [{ id: "claude-opus-5-5", label: "Opus 5.5" }], default_model: "",
    keyless: false, native_resume: true, effort_levels: ["low", "high"], default_effort: "high",
    permission_modes: [{ id: "default", label: "Ask first", description: "" }], default_permission_mode: "default",
    cli_installed: true, typeahead: [],
  }],
} as AgentChatCatalog;

const project = { id: "p1", path: "/repo", name: "App", color: null, pinned: false, archived: false, scratch: false,
  created_at: 0, last_opened_at: 0, exists: true, chats: 0, workspaces: [] } as IdeProject;

function sessionRow(extra: Partial<AgentChatSession> = {}): AgentChatSession {
  return { session_id: "s1", title: "fix the login test", provider: "claude-api", model: "", effort: "high", cwd: "/repo",
    permission_mode: "default", surface: "agent", vendor_session: null, created_ms: 1, updated_ms: 2, message_count: 1, preview: "", ...extra };
}

beforeEach(() => {
  resetTypeaheadCache();
  localStorage.clear();
  vi.stubGlobal("WebSocket", FakeSocket);
  // The thread search's list (cmdk) measures itself; jsdom has no ResizeObserver.
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  Element.prototype.scrollIntoView ??= () => {};
  FakeSocket.instances = [];
  api.fetchAgentChatCatalog.mockReset().mockResolvedValue(CATALOG);
  api.fetchAgentConnections.mockReset().mockResolvedValue([]);
  api.fetchProviderHealth.mockReset().mockResolvedValue([]);
  api.fetchAgentChatSessions.mockReset().mockResolvedValue([]);
  api.createAgentChatSession.mockReset().mockResolvedValue(sessionRow());
  api.sendAgentChatMessage.mockReset().mockResolvedValue({ turn_id: "t1" });
  api.patchAgentChatSession.mockReset().mockResolvedValue(sessionRow());
  api.searchAgentChatSessions.mockReset().mockResolvedValue([]);
  api.dismissAside.mockReset().mockResolvedValue(undefined);
  api.fetchTypeahead.mockReset().mockResolvedValue({ trigger: "/", items: [], truncated: false });
  useIdeProjectsStore.setState({ projects: [project], activeWorkspaceId: null });
  useIdeThreadsStore.setState({ layout: "threads", selection: { projectId: "p1", sessionId: null }, projectOf: {}, seen: {}, archived: {}, focusNonce: 0 });
  useThreadChatStore.getState().newChat();
  useThreadChatStore.setState({ outbox: [] });
  useThreadSubagentsStore.setState({ sessionId: null, rows: [], open: null });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Project chat", () => {
  const workspace = { id: "work", path: "/checkout", name: "Fix" };
  const owner: IdeProject = { ...project, workspaces: [{
    id: workspace.id, name: workspace.name, folder: workspace.path, branch: null, terminals: 1, live_terminals: 1,
    focus_mode: false, active: true, status: "open", restorable: true, created_at: 0, last_active_at: 0,
  }] };
  const other = { ...project, id: "p2", path: "/repo/child", name: "Other" };
  const frame = (mainVisible = false, folder = workspace) => <>
    <div ref={setProjectChatHost} />
    <ProjectChatFrame onScreen workspace={folder} mainVisible={mainVisible}><input data-testid="editor" /></ProjectChatFrame>
  </>;

  beforeEach(() => {
    useIdeProjectsStore.setState({ projects: [owner, other], loaded: true });
    useIdeThreadsStore.setState({ layout: "threads", pane: null, split: [], selection: { projectId: "p1", sessionId: "main" } });
    useThreadChatStore.setState({ sessions: [] });
  });

  it("uses a workspace or remembered checkout, never an unrelated project", () => {
    expect(projectAt(workspace, [owner, other], "")).toBe(owner);
    expect(projectAt({ ...workspace, path: other.path }, [owner, other], owner.id)).toBe(other);
    expect(projectAt(workspace, [project, other], "p1")).toBe(project);
    expect(projectAt({ ...workspace, path: "/repo/child/src" }, [project, other], "")).toBe(other);
    expect(projectAt(workspace, [project, other], "")).toBeNull();
    expect(projectAt(workspace, [{ ...owner, archived: true }], "")).toBeNull();
    expect(projectAt(null, [project], "p1")).toBeNull();
  });

  it("follows a sidebar project switch behind the editor without overriding the grid", () => {
    useIdeThreadsStore.setState({ selection: { projectId: owner.id, sessionId: null } });
    render(<ThreadView onScreen={false} />);
    const folder = () => useIdeChatStore.getState().threadWorkspace?.path;
    expect(folder()).toBe(owner.path);
    act(() => useIdeThreadsStore.setState({ selection: { projectId: other.id, sessionId: null } }));
    expect(folder()).toBe(other.path);
    act(() => useIdeThreadsStore.setState({ layout: "grid", selection: { projectId: owner.id, sessionId: null } }));
    expect(folder()).toBe(other.path);
  });

  it("marks a visible main chat and keeps the independent panel, focus and drafts across toggles", async () => {
    const { rerender } = render(frame(true));
    const button = screen.getByTestId("project-chat-toggle");
    expect(button.dataset.chatVisible).toBe("true");
    expect(button.getAttribute("aria-expanded")).toBe("false");
    rerender(frame(false));
    expect(button.dataset.chatVisible).toBe("false");
    const editor = screen.getByTestId("editor");
    fireEvent.click(button);
    const box = screen.getByTestId("thread-composer-input") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "unsent panel text" } });
    editor.focus();
    expect(button.dataset.chatVisible).toBe("true");
    expect(button.getAttribute("aria-expanded")).toBe("true");
    fireEvent.keyDown(box, { key: "Escape" });
    expect(document.activeElement).toBe(button);
    expect(button.dataset.chatVisible).toBe("false");
    fireEvent.click(button);
    expect(document.activeElement).toBe(box);
    expect(box.value).toBe("unsent panel text");
    expect(screen.getByTestId("editor")).toBe(editor);
    rerender(frame(false, { id: "child", path: other.path, name: other.name }));
    expect((screen.getByTestId("thread-composer-input") as HTMLTextAreaElement).value).toBe("");
    expect(screen.getByTestId("thread-folder").textContent).toBe(other.name);
    expect(api.createAgentChatSession).not.toHaveBeenCalled();
    expect(api.sendAgentChatMessage).not.toHaveBeenCalled();
  });

  it.each(["threads", "grid"] as const)("keeps sidebar picks beside the workspace in %s", async (layout) => {
    const rows = [sessionRow(), sessionRow({ session_id: "main", title: "Main chat" }),
      sessionRow({ session_id: "child", cwd: other.path, title: "Child chat" })];
    api.fetchAgentChatSessions.mockResolvedValue(rows);
    useIdeProjectsStore.setState({ viewLive: true });
    useIdeThreadsStore.setState({ layout, pinned: { child: 10 } });
    useEventStore.setState({ activeSection: "agentic-ide" });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    try {
      render(<QueryClientProvider client={client}><ThreadTree />{frame()}</QueryClientProvider>);
      const toggle = screen.getByTestId("project-chat-toggle");
      expect(toggle.querySelector(".lucide-panel-left")).toBeTruthy();
      fireEvent.click(toggle);
      const history = screen.getByTestId("sidebar-chat-list");
      expect(history.hidden).toBe(false);
      const row = await within(history).findByTestId("thread-row-s1");
      if (layout === "grid") {
        expect(screen.getByTestId("sidebar-grid-list").hidden).toBe(false);
        expect(within(history).queryByText("Child chat")).toBeNull();
      }
      const box = screen.getByTestId("thread-composer-input");
      fireEvent.change(box, { target: { value: "keep this draft" } });
      fireEvent.click(within(row).getByText("fix the login test"));
      expect(row.querySelector('[aria-current="page"]')).toBeTruthy();
      expect(screen.getByTestId("project-chat-picker").textContent).toContain("fix the login test");
      expect(useIdeThreadsStore.getState().selection.sessionId).toBe("main");
      expect(useIdeThreadsStore.getState().layout).toBe(layout);
      fireEvent.click(screen.getByTestId("thread-new-p1"));
      expect((screen.getByTestId("thread-composer-input") as HTMLTextAreaElement).value).toBe("keep this draft");
      fireEvent.click(toggle);
      expect(history.hidden).toBe(layout === "grid");
      expect(api.createAgentChatSession).not.toHaveBeenCalled();
      expect(api.sendAgentChatMessage).not.toHaveBeenCalled();
    } finally {
      useIdeThreadsStore.setState({ pinned: {} });
      useEventStore.setState({ activeSection: "chats" });
      client.clear();
    }
  });

  it("filters by project, excludes team and archived rows and opens the selected chat in its own store", async () => {
    const rows = [sessionRow(), sessionRow({ session_id: "nested", cwd: other.path, title: "Child project" }),
      sessionRow({ session_id: "team", team_id: "team-one", title: "Member" }),
      sessionRow({ session_id: "archived", title: "Archived thread" }),
      sessionRow({ session_id: "external", cwd: "/outside", title: "Worktree chat" })];
    useIdeThreadsStore.setState({ projectOf: { external: owner.id }, archived: { archived: 1 } });
    api.fetchAgentChatSessions.mockResolvedValue(rows);
    render(frame());
    fireEvent.click(screen.getByTestId("project-chat-toggle"));
    await waitFor(() => expect(useThreadChatStore.getState().sessions).toHaveLength(5));
    fireEvent.click(screen.getByTestId("project-chat-picker"));
    const options = within(screen.getByTestId("project-chat-picker-panel"));
    expect(options.getByText("fix the login test")).toBeTruthy();
    for (const name of ["Child project", "Member", "Archived thread"]) expect(options.queryByText(name)).toBeNull();
    fireEvent.click(options.getByText("Worktree chat"));
    expect(FakeSocket.instances.filter((ws) => ws.url.includes("/external/ws"))).toHaveLength(1);
    expect(useIdeThreadsStore.getState().selection.sessionId).toBe("main");
    fireEvent.click(screen.getByTestId("project-chat-new"));
    expect(screen.getByTestId("thread-folder").getAttribute("title")).toBe(workspace.path);
    expect(api.createAgentChatSession).not.toHaveBeenCalled();
    expect(api.patchAgentChatSession).not.toHaveBeenCalled();
  });

  it("creates exactly once on first send in the editor checkout and leaves the sidebar selection alone", async () => {
    api.createAgentChatSession.mockResolvedValue(sessionRow({ session_id: "fresh", cwd: workspace.path }));
    render(frame());
    fireEvent.click(screen.getByTestId("project-chat-toggle"));
    await waitFor(() => expect(screen.getByTestId("thread-model-picker").textContent).toContain("Opus"));
    const box = screen.getByTestId("thread-composer-input");
    fireEvent.change(box, { target: { value: "test checkout" } });
    await act(async () => { fireEvent.keyDown(box, { key: "Enter" }); });
    await waitFor(() => expect(api.sendAgentChatMessage).toHaveBeenCalledTimes(1));
    expect(api.createAgentChatSession).toHaveBeenCalledTimes(1);
    expect(api.createAgentChatSession).toHaveBeenCalledWith(expect.objectContaining({
      cwd: workspace.path, surface: "agent", provider: CATALOG.providers[0].id,
    }));
    expect(useIdeThreadsStore.getState().selection.sessionId).toBe("main");
    expect(useIdeThreadsStore.getState().projectOf.fresh).toBe(project.id);
    expect(screen.getByTestId("project-chat-picker").textContent).toContain("fix the login test");
  });
});

describe("ThreadView", () => {
  it("keeps a Devin message when no project folder is selected", async () => {
    const devin = { ...CATALOG.providers[0], id: "devin", label: "Devin", family: "devin", agent: "devin", runner: "devin-cli", keyless: true, auth_signed_in: true };
    api.fetchAgentChatCatalog.mockResolvedValue({ ...CATALOG, providers: [devin] });
    useIdeProjectsStore.setState({ projects: [{ ...project, path: "" }] });
    useThreadChatStore.getState().newChat();
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("devin"));
    expect(useThreadChatStore.getState().draft.cwd).toBe("");
    const box = screen.getByTestId("thread-composer-input") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "Fix the build" } });
    await act(async () => { fireEvent.keyDown(box, { key: "Enter" }); });
    expect(screen.getByRole("alert").textContent).toContain("Choose a project folder");
    expect(box.value).toBe("Fix the build");
    expect(api.createAgentChatSession).not.toHaveBeenCalled();
  });

  it("opens a saved session before project discovery and keeps typed text when it completes", async () => {
    useIdeProjectsStore.setState({ projects: [], loaded: false });
    useIdeThreadsStore.getState().openThread("restored", "p1");
    render(<ThreadView onScreen />);
    expect(screen.queryByTestId("thread-view-empty")).toBeNull();
    const socket = FakeSocket.instances.find((ws) => ws.url.includes("/restored/ws"));
    expect(socket).toBeTruthy();
    await act(async () => socket!.onmessage!({ data: JSON.stringify({
      type: "snapshot", session: sessionRow({ session_id: "restored" }),
      events: [{ seq: 1, kind: "assistant_text", ts_ms: 2, payload: { text: "Last response", turn_id: "turn" } }],
    }) }));
    expect(screen.getByText("Last response")).toBeTruthy();
    const input = screen.getByTestId("thread-composer-input") as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: "While loading" } });
    act(() => useIdeProjectsStore.getState().publish([project], null));
    expect(screen.getByTestId("thread-composer-input")).toBe(input);
    expect(input.value).toBe("While loading");
    expect(FakeSocket.instances.filter((ws) => ws.url.includes("/restored/ws"))).toHaveLength(1);
  });

  it("waits for the library before offering to connect a folder for an empty draft", () => {
    useIdeProjectsStore.setState({ projects: [], loaded: false });
    render(<ThreadView onScreen />);
    expect(screen.queryByTestId("thread-view-empty")).toBeNull();
    expect(screen.queryByTestId("thread-composer-input")).toBeNull();
    act(() => useIdeProjectsStore.getState().publish([], null));
    expect(screen.getByTestId("thread-view-empty")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try safe playground repo" }));
    expect(useIdeProjectsStore.getState().action?.kind).toBe("open-playground");
  });

  it("pre-fills the composer with a starter prompt without auto-sending", async () => {
    const { prefillThreadDraft, threadDrafts } = await import("./threadDraftText");
    const starter = "Find why `test_pricing.py` fails, fix the bug in `pricing.py`, re-run `python -m unittest`, and summarize the diff.";
    prefillThreadDraft("draft:p1", starter);
    render(<ThreadView onScreen />);
    const box = screen.getByTestId("thread-composer-input") as HTMLTextAreaElement;
    expect(box.value).toBe(starter);
    expect(api.createAgentChatSession).not.toHaveBeenCalled();
    expect(api.sendAgentChatMessage).not.toHaveBeenCalled();
    threadDrafts.delete("draft:p1");
  });

  it("starts a new thread in the project's folder with its first message", async () => {
    render(<ThreadView onScreen />);
    expect(screen.getByText(/What should we build in/)).toBeTruthy();
    expect(screen.getByTestId("thread-project-picker").textContent).toContain("App");
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
    await waitFor(() => expect(useThreadChatStore.getState().draft.cwd).toBe("/repo"));

    const box = screen.getByTestId("thread-composer-input");
    fireEvent.change(box, { target: { value: "fix the login test" } });
    await act(async () => { fireEvent.keyDown(box, { key: "Enter" }); });

    await waitFor(() => expect(api.sendAgentChatMessage).toHaveBeenCalled());
    expect(api.createAgentChatSession).toHaveBeenCalledWith(expect.objectContaining({ provider: "claude-api", cwd: "/repo", surface: "agent" }));
    expect(api.sendAgentChatMessage.mock.calls[0][1]).toBe("fix the login test");
    await waitFor(() => expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: "s1" }));
    expect(useIdeThreadsStore.getState().projectOf).toEqual({ s1: "p1" });
  });

  it("keeps the start page while a call has only just begun, and docks the box with the first words", async () => {
    const call = { phase: "listening", heard: "", level: 0, can_mute: true, can_send: false };
    const row = sessionRow({ title: "", message_count: 0 });
    useThreadChatStore.setState({ sessions: [row], activeSessionId: "s1", activeSession: row, timeline: { ...EMPTY_TIMELINE, voiceCall: call as VoiceCall } });
    useWorkspacePanesStore.setState({ panes: [{ workspace_id: "w1", name: "T1", history_id: "h1", thread_id: "s1", agent: "claude", display_name: "Claude Code", status: "live" } as WorkspacePaneRow] });
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" }, projectOf: { s1: "p1" } });
    render(<ThreadView onScreen />);
    expect(screen.getByText(/What should we build in/)).toBeTruthy();
    expect(screen.getByTestId("thread-call").dataset.phase).toBe("listening");
    expect(screen.queryByTestId("thread-composer-input")).toBeNull();
    act(() => useThreadChatStore.setState((state) => ({
      timeline: reduceEvents(state.timeline, [{ seq: 1, ts_ms: 1, kind: "user_message", payload: { text: "Clean up", spoken: true } }]),
    })));
    expect(screen.queryByText(/What should we build in/)).toBeNull();
    expect(screen.getByTestId("thread-user-message").textContent).toContain("Clean up");
    expect(screen.getByTestId("thread-call")).toBeTruthy();
    useWorkspacePanesStore.setState({ panes: [] });
  });

  describe("a sent message", () => {
    /** The server takes its time; `answer()` lets it through, so the thread is free for the next test. */
    const heldAnswer = () => {
      let answer: () => void = () => {};
      api.sendAgentChatMessage.mockReturnValue(new Promise((resolve) => { answer = () => resolve({ turn_id: "" }); }));
      return () => act(async () => answer());
    };
    const type = (value: string) => {
      const box = screen.getByTestId("thread-composer-input") as HTMLTextAreaElement;
      fireEvent.change(box, { target: { value } });
      fireEvent.keyDown(box, { key: "Enter" });
      return box;
    };

    it("is in the thread, with the agent getting ready, before the server answers", async () => {
      useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
      useThreadChatStore.setState({ sessions: [sessionRow()] });
      api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
      const answer = heldAnswer();
      render(<ThreadView onScreen />);
      await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
      act(() => useThreadChatStore.getState().ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "earlier" } }));

      const box = type("make it instant");
      // No await: this is the frame of the keystroke itself.
      expect(box.value).toBe("");
      expect(screen.getAllByTestId("thread-user-message").at(-1)!.textContent).toContain("make it instant");
      expect(screen.getByTestId("thread-working").textContent).toContain("Getting ready");

      act(() => useThreadChatStore.getState().ingest({ seq: 2, ts_ms: 1001, kind: "user_message", payload: { text: "make it instant" } }));
      expect(screen.getAllByTestId("thread-user-message")).toHaveLength(2);
      await answer();
    });

    it("shows while a new thread's worktree is made, and comes back with the reason when that fails", async () => {
      let fail: (error: Error) => void = () => {};
      vi.mocked(prepareGit).mockReturnValueOnce(new Promise((_, reject) => { fail = reject; }));
      vi.mocked(inspectGit).mockResolvedValue({ is_repo: true, branch: "main", branches: ["main"], changes: [], remotes: [] } as never);
      render(<ThreadView onScreen />);
      await waitFor(() => expect(useThreadChatStore.getState().draft.cwd).toBe("/repo"));
      await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
      fireEvent.click(await screen.findByTestId("thread-worktree-toggle"));

      const box = type("start in a worktree");
      expect(screen.getByTestId("thread-user-message").textContent).toContain("start in a worktree");
      expect(screen.queryByText(/What should we build in/)).toBeNull();
      expect(screen.getByTestId("thread-composer-input")).toBe(box);
      expect(api.createAgentChatSession).not.toHaveBeenCalled();

      await act(async () => fail(new Error("no space left")));
      expect(screen.queryByTestId("thread-user-message")).toBeNull();
      expect(screen.getByText(/What should we build in/)).toBeTruthy();
      expect(box.value).toBe("start in a worktree");
      expect(screen.getByRole("alert").textContent).toBe("no space left");
    });

    it("stays out of another project's draft", async () => {
      api.createAgentChatSession.mockReturnValue(new Promise(() => {}));
      useIdeProjectsStore.setState({ projects: [project, { ...project, id: "p2", path: "/two", name: "Two" }] });
      render(<ThreadView onScreen />);
      await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
      type("for the first project");
      expect(screen.getByTestId("thread-user-message")).toBeTruthy();
      act(() => useIdeThreadsStore.getState().newThread("p2"));
      expect(screen.queryByTestId("thread-user-message")).toBeNull();
    });

    it("waits in the tray at once while the agent works, then becomes the server's row", async () => {
      useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
      useThreadChatStore.setState({ sessions: [sessionRow()] });
      api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
      api.fetchAgentChatQueue.mockResolvedValue({ paused: false, items: [] });
      const answer = heldAnswer();
      render(<ThreadView onScreen />);
      await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
      const store = useThreadChatStore.getState();
      act(() => {
        store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "refactor the parser" } });
        store.ingest({ seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" } });
      });
      type("then the docs");
      expect(screen.getByTestId("thread-queue-item").textContent).toContain("then the docs");
      expect((screen.getByTestId("thread-queue-send-now") as HTMLButtonElement).disabled).toBe(true);
      expect(screen.getAllByTestId("thread-user-message")).toHaveLength(1);

      act(() => store.ingest({ seq: 3, ts_ms: 1000, kind: "notice", payload: { kind: "message_queued", queue_id: "q1", text: "then the docs" } }));
      expect(screen.getAllByTestId("thread-queue-item")).toHaveLength(1);
      expect((screen.getByTestId("thread-queue-send-now") as HTMLButtonElement).disabled).toBe(false);
      await answer();
    });
  });

  it("opens IDE actions with $ without fetching skills or sending a turn", async () => {
    api.fetchAgentChatCatalog.mockResolvedValue({ ...CATALOG, providers: [{ ...CATALOG.providers[0], typeahead: ["/", "@", "$"] }] });
    useThreadChatStore.getState().newChat();
    render(<ThreadView onScreen />);
    const box = screen.getByTestId("thread-composer-input") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "$" } });
    const item = await screen.findByTestId("composer-typeahead-item");
    expect(item.textContent).toContain("$ship");
    fireEvent.change(box, { target: { value: "$sh" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(await screen.findByTestId("ship-dialog")).toBeTruthy();
    expect(box.value).toBe("");
    expect(api.fetchTypeahead.mock.calls.some(([args]) => args.trigger === "$")).toBe(false);
    expect(api.sendAgentChatMessage).not.toHaveBeenCalled();
    expect(api.createAgentChatSession).not.toHaveBeenCalled();
  });

  it("names the agent's own shortcuts in the empty box", async () => {
    api.fetchAgentChatCatalog.mockResolvedValue({ ...CATALOG, providers: [{ ...CATALOG.providers[0], typeahead: ["/", "@"] }] });
    // A fresh draft reads the catalog again, now with this agent's shortcuts.
    useThreadChatStore.getState().newChat();
    render(<ThreadView onScreen />);
    const box = screen.getByTestId("thread-composer-input");
    await waitFor(() => expect(box.getAttribute("placeholder")).toBe("Ask anything. @ files, / commands & skills, $ Dodaios actions"));
  });

  it("starts a new thread on the agent and model the person picked last", async () => {
    localStorage.setItem("jarvis.ide.threadSeat.v1", JSON.stringify({ provider: "claude-api", model: "claude-opus-5-5", effort: "low", permissionMode: "default" }));
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft).toEqual(expect.objectContaining({ provider: "claude-api", model: "claude-opus-5-5", effort: "low" })));
    await waitFor(() => expect(screen.getByTestId("thread-model-picker").textContent).toContain("Opus 5.5"));
  });

  it.each(["auto", "bypassPermissions"])("starts the person's first own thread in the agent's default after one an agent opened in %s", async (mode) => {
    const modes = ["default", "auto", "bypassPermissions"].map((id) => ({ id, label: id, description: "" }));
    api.fetchAgentChatCatalog.mockResolvedValue({ ...CATALOG, providers: [{ ...CATALOG.providers[0], permission_modes: modes }] });
    const opened = sessionRow({ session_id: "theirs", permission_mode: mode, started_by: "society:lead" });
    useThreadChatStore.setState({ sessions: [opened], catalog: null });
    useIdeThreadsStore.getState().openThread("theirs", "p1");
    render(<ThreadView onScreen />);
    const socket = FakeSocket.instances.find((ws) => ws.url.includes("/theirs/ws"));
    await act(async () => socket!.onmessage!({ data: JSON.stringify({ type: "snapshot", session: opened, events: [] }) }));
    await waitFor(() => expect(useThreadChatStore.getState().catalog).toBeTruthy());
    expect(useThreadChatStore.getState().draft.permissionMode).toBe(mode);
    act(() => useIdeThreadsStore.getState().newThread("p1"));
    await waitFor(() => expect(useThreadChatStore.getState().draft.permissionMode).toBe("default"));
    const box = screen.getByTestId("thread-composer-input");
    fireEvent.change(box, { target: { value: "Mine" } });
    await act(async () => { fireEvent.keyDown(box, { key: "Enter" }); });
    await waitFor(() => expect(api.createAgentChatSession).toHaveBeenCalledWith(expect.objectContaining({ permission_mode: "default" })));
  });

  it("remembers a model picked in a thread an agent opened without that thread's access mode", () => {
    const draft = { ...useThreadChatStore.getState().draft, provider: "claude-api", model: "claude-opus-5-5", permissionMode: "bypassPermissions" };
    const theirs = sessionRow({ permission_mode: "bypassPermissions", started_by: "society:lead" });
    const state = { ...useThreadChatStore.getState(), catalog: CATALOG, draft, activeSession: theirs };
    rememberPick(state, { model: draft.model });
    expect(rememberedSeat()).toMatchObject({ model: draft.model, permissionMode: "default" });
    rememberPick(state, { permissionMode: "bypassPermissions" }); // the person picks the mode itself
    expect(rememberedSeat()?.permissionMode).toBe("bypassPermissions");
    rememberPick({ ...state, draft: { ...draft, permissionMode: "auto" } }, { effort: "low" });
    expect(rememberedSeat()?.permissionMode).toBe("bypassPermissions");
    rememberPick({ ...state, activeSession: sessionRow() }, { model: draft.model });
    expect(rememberedSeat()?.permissionMode).toBe("bypassPermissions");
  });

  it("files a thread started in a draft under its project when the person moved on meanwhile", async () => {
    let finishCreate: (row: AgentChatSession) => void = () => {};
    api.createAgentChatSession.mockReturnValue(new Promise<AgentChatSession>((resolve) => { finishCreate = resolve; }));
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.cwd).toBe("/repo"));
    const box = screen.getByTestId("thread-composer-input");
    fireEvent.change(box, { target: { value: "start something" } });
    await act(async () => { fireEvent.keyDown(box, { key: "Enter" }); });
    await waitFor(() => expect(api.createAgentChatSession).toHaveBeenCalled());

    // The person opens another thread before the first one exists.
    act(() => useIdeThreadsStore.getState().openThread("other", "p1"));
    await act(async () => { finishCreate(sessionRow({ session_id: "s-new" })); });

    await waitFor(() => expect(useIdeThreadsStore.getState().projectOf).toEqual({ "s-new": "p1" }));
    expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: "other" });
    await waitFor(() => expect(useThreadChatStore.getState().activeSessionId).toBe("other"));
  });

  it("shows a listed question before history and keeps the draft across replay", () => {
    const events = [
      { seq: 90, ts_ms: 1000, kind: "assistant_text", payload: { turn_id: "t", text: "Ready for review" } },
      { seq: 92, ts_ms: 1100, kind: "question_required", payload: {
        turn_id: "t", question_id: "q", deferred: true, question: "Continue?", kind: "text",
      } },
    ];
    const row = sessionRow({ session_id: "waiting", needs: "question", question_preview: events });
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: row.session_id } });
    api.fetchAgentChatSessions.mockResolvedValue([row]);
    useThreadChatStore.setState({ sessions: [row], activeSessionId: row.session_id, activeSession: row,
      opening: true, timeline: EMPTY_TIMELINE });
    render(<ThreadView onScreen />);
    expect(screen.getByText("Ready for review")).toBeTruthy();
    const input = within(screen.getByTestId("thread-question")).getByRole("textbox") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "Please wait" } });
    expect(useThreadChatStore.getState().timeline.lastSeq).toBe(0);
    act(() => useThreadChatStore.setState({ opening: false, timeline: reduceEvents(EMPTY_TIMELINE, events) }));
    expect(within(screen.getByTestId("thread-question")).getByRole("textbox")).toHaveProperty("value", "Please wait");
    act(() => useThreadChatStore.getState().ingest({ seq: 93, ts_ms: 1200, kind: "question_resolved",
      payload: { turn_id: "t", question_id: "q" } }));
    expect(screen.queryByTestId("thread-question")).toBeNull();
  });

  it.each(["", "remote"])("only previews successful path-only inspections on the local computer (%s)", computer_id => {
    const row = sessionRow({ computer_id });
    const timeline = reduceEvents(EMPTY_TIMELINE, [
      { seq: 1, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t" } },
      { seq: 2, ts_ms: 1100, kind: "tool_call", payload: {
        turn_id: "t", call_id: "c", name: "view_image", image_mode: "inspect", input: { path: "/repo/layout.png" },
      } },
      { seq: 3, ts_ms: 1200, kind: "tool_result", payload: { turn_id: "t", call_id: "c", output: "done" } },
    ]);
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: row.session_id } });
    api.fetchAgentChatSessions.mockResolvedValue([row]);
    useThreadChatStore.setState({ sessions: [row], activeSessionId: row.session_id, activeSession: row, opening: false, timeline });
    render(<ThreadView onScreen />);
    const turn = screen.getByTestId("thread-turn");
    const preview = turn.querySelector("img");
    if (computer_id) expect(preview).toBeNull();
    else expect(preview?.getAttribute("src")).toContain("/file?path=layout.png");
  });

  it("draws the turn: the message, the work as one line, the answer and how long it took", async () => {
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
    render(<ThreadView onScreen />);
    const store = useThreadChatStore.getState();
    act(() => {
      store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "fix the login test" } });
      store.ingest({ seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" } });
      store.ingest({ seq: 3, ts_ms: 1100, kind: "tool_call", payload: { turn_id: "t1", call_id: "c1", name: "Bash", input: { command: "npm test" } } });
      store.ingest({ seq: 4, ts_ms: 1200, kind: "tool_result", payload: { turn_id: "t1", call_id: "c1", output: "ok", is_error: false, duration_ms: 100 } });
      store.ingest({ seq: 5, ts_ms: 1300, kind: "tool_call", payload: { turn_id: "t1", call_id: "c2", name: "Read", input: { file_path: "/repo/src/login.ts" } } });
      store.ingest({ seq: 6, ts_ms: 1400, kind: "tool_result", payload: { turn_id: "t1", call_id: "c2", output: "code", is_error: false, duration_ms: 50 } });
      store.ingest({ seq: 7, ts_ms: 1500, kind: "assistant_text", payload: { turn_id: "t1", message_id: "m1", text: "The test passes now." } });
      store.ingest({ seq: 8, ts_ms: 4000, kind: "turn_finished", payload: { turn_id: "t1", status: "done", duration_ms: 3000, usage: null, error: null } });
    });
    expect(screen.getByTestId("thread-user-message").textContent).toContain("fix the login test");
    expect(screen.getByText("The test passes now.")).toBeTruthy();
    expect(screen.getByTestId("thread-turn").getAttribute("data-status")).toBe("done");
    expect(screen.getByText(/Worked for/)).toBeTruthy();
    // A finished turn folds every step behind one line; the answer stays in view.
    expect(screen.getByTestId("thread-worked-for").textContent).toContain("Worked for 3.0s");
    expect(screen.queryByTestId("thread-worked-steps")).toBeNull();
    expect(screen.queryByText("npm test")).toBeNull();
    fireEvent.click(screen.getByTestId("thread-worked-for"));
    expect(screen.getByTestId("thread-worked-steps")).toBeTruthy();
  });

  it("draws Claude Code's magic words in the rainbow, in the box and in the sent message", async () => {
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
    const box = screen.getByTestId("thread-composer-input");
    fireEvent.change(box, { target: { value: "fix the login test" } });
    expect(screen.queryByTestId("thread-composer-magic")).toBeNull();
    fireEvent.change(box, { target: { value: "ultrathink: fix the login test" } });
    const backdrop = screen.getByTestId("thread-composer-magic");
    expect(backdrop.textContent).toContain("ultrathink: fix the login test");
    expect(within(backdrop).getByTestId("magic-word").textContent).toBe("ultrathink");
    // The textarea's own text turns see-through, so the backdrop's colours show.
    expect(box.className).toContain("text-transparent");

    act(() => {
      useThreadChatStore.getState().ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "ultracode the migration" } });
    });
    await waitFor(() => expect(within(screen.getByTestId("thread-user-message")).getByTestId("magic-word").textContent).toBe("ultracode"));
  });

  it("names a thread dropped from the sidebar inside the sentence and sends it as that thread's link", async () => {
    const other = sessionRow({ session_id: "s2", title: "Fix the login redirect after the OAuth callback" });
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow(), other]);
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
    // The sidebar's list, which a drop reads the thread's title from.
    act(() => { useThreadChatStore.setState({ sessions: [sessionRow(), other] }); });
    const box = screen.getByTestId("thread-composer-input") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "wait for" } });
    const drop = box.closest("[data-thread-mention-drop]") as HTMLElement;
    const dataTransfer = {
      types: ["application/x-jarvis-thread"], effectAllowed: "copyMove", dropEffect: "none",
      getData: (type: string) => (type === "application/x-jarvis-thread" ? "s2" : ""),
    };
    fireEvent.dragEnter(drop, { dataTransfer });
    fireEvent.dragOver(drop, { dataTransfer });
    fireEvent.drop(drop, { dataTransfer });
    // The whole title, drawn as a pill in the box.
    expect(box.value).toBe("wait for @Fix the login redirect after the OAuth callback ");
    const pill = within(screen.getByTestId("thread-composer-magic")).getByTestId("thread-mention");
    expect(pill.textContent).toBe("@Fix the login redirect after the OAuth callback");

    fireEvent.change(box, { target: { value: `${box.value}before you merge` } });
    await act(async () => { fireEvent.keyDown(box, { key: "Enter" }); });
    await waitFor(() => expect(api.sendAgentChatMessage).toHaveBeenCalled());
    expect(api.sendAgentChatMessage.mock.calls[0][1]).toBe("wait for [Fix the login redirect after the OAuth callback](thread:s2) before you merge");
  });

  it("shows the box takes a thread while one is dragged, its own thread included", async () => {
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
    act(() => { useThreadChatStore.setState({ sessions: [sessionRow()] }); });
    expect(screen.queryByTestId("thread-mention-hint")).toBeNull();
    act(() => setDraggedThread("s1"));
    expect(screen.getByTestId("thread-mention-hint").textContent).toContain("Drop here to name this agent");
    const box = screen.getByTestId("thread-composer-input") as HTMLTextAreaElement;
    const dataTransfer = { types: ["application/x-jarvis-thread"], effectAllowed: "copyMove", dropEffect: "none", getData: () => "s1" };
    fireEvent.drop(box.closest("[data-thread-mention-drop]") as HTMLElement, { dataTransfer });
    expect(box.value).toBe("@fix the login test ");
    act(() => setDraggedThread(null));
    expect(screen.queryByTestId("thread-mention-hint")).toBeNull();
    // Drafts outlive the view; the next test starts with an empty box.
    fireEvent.change(box, { target: { value: "" } });
  });

  it("takes a named thread out whole with one Backspace", async () => {
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow(), sessionRow({ session_id: "s2", title: "Login" })]);
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
    act(() => { useThreadChatStore.setState({ sessions: [sessionRow(), sessionRow({ session_id: "s2", title: "Login" })] }); });
    const box = screen.getByTestId("thread-composer-input") as HTMLTextAreaElement;
    const dataTransfer = { types: ["application/x-jarvis-thread"], effectAllowed: "copyMove", dropEffect: "none", getData: () => "s2" };
    fireEvent.drop(box.closest("[data-thread-mention-drop]") as HTMLElement, { dataTransfer });
    expect(box.value).toBe("@Login ");
    fireEvent.change(box, { target: { value: "@Login" } });
    box.setSelectionRange(6, 6);
    fireEvent.keyDown(box, { key: "Backspace" });
    expect(box.value).toBe("");
  });

  it("draws a slash command the agent knows in blue, in the box and in the sent message", async () => {
    api.fetchAgentChatCatalog.mockResolvedValue({ ...CATALOG, providers: [{ ...CATALOG.providers[0], typeahead: ["/", "@"] }] });
    api.fetchTypeahead.mockResolvedValue({ trigger: "/", truncated: false,
      items: [{ value: "goal", label: "goal", hint: "Set a goal", kind: "command", group: "cli" }] });
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
    const box = screen.getByTestId("thread-composer-input");
    // A name the agent does not know stays plain: that is how a typo shows.
    fireEvent.change(box, { target: { value: "/gaol ship the release" } });
    await waitFor(() => expect(api.fetchTypeahead).toHaveBeenCalled());
    expect(screen.queryByTestId("thread-composer-magic")).toBeNull();
    fireEvent.change(box, { target: { value: "/goal ship the release" } });
    const backdrop = await screen.findByTestId("thread-composer-magic");
    // Only the command is blue; the words after it keep the normal colour.
    expect(within(backdrop).getByTestId("command-word").textContent).toBe("/goal");
    expect(within(backdrop).getByTestId("command-word").className).toContain("text-info");
    expect(box.className).toContain("text-transparent");

    act(() => {
      useThreadChatStore.getState().ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "/goal ship the release" } });
    });
    await waitFor(() => expect(within(screen.getByTestId("thread-user-message")).getByTestId("command-word").textContent).toBe("/goal"));
  });

  it("asks for the command list again when the first read failed", async () => {
    api.fetchAgentChatCatalog.mockResolvedValue({ ...CATALOG, providers: [{ ...CATALOG.providers[0], typeahead: ["/", "@"] }] });
    api.fetchTypeahead.mockRejectedValueOnce(new Error("cli starting")).mockResolvedValue({ trigger: "/", truncated: false,
      items: [{ value: "goal", label: "goal", hint: "Set a goal", kind: "command", group: "cli" }] });
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
    const box = screen.getByTestId("thread-composer-input");
    // Pasted whole: the caret never sits in the command, so no list opens.
    fireEvent.change(box, { target: { value: "/goal ship the release" } });
    await waitFor(() => expect(api.fetchTypeahead).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId("thread-composer-magic")).toBeNull();
    fireEvent.change(box, { target: { value: "/goal ship the release now" } });
    const backdrop = await screen.findByTestId("thread-composer-magic");
    expect(within(backdrop).getByTestId("command-word").textContent).toBe("/goal");
  });

  it("shows a side question (/btw) as one card that its answer fills, and closes it", async () => {
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
    act(() => {
      useThreadChatStore.getState().ingest({ seq: 1, ts_ms: Date.now(), kind: "notice",
        payload: { kind: "aside_asked", aside_id: "a1", text: "why two parsers?", question: "why two parsers?" } });
    });
    const card = await screen.findByTestId("thread-aside");
    expect(within(card).getByTestId("command-word").textContent).toBe("/btw");
    expect(card.textContent).toContain("why two parsers?");
    expect(within(card).getByTestId("thread-aside-answer").textContent).toContain("Answering beside the work");
    // Never a message of the conversation.
    expect(screen.queryByTestId("thread-user-message")).toBeNull();

    act(() => {
      useThreadChatStore.getState().ingest({ seq: 2, ts_ms: Date.now(), kind: "notice",
        payload: { kind: "aside_answered", aside_id: "a1", status: "done", answer: "One reads tabs, one spaces." } });
    });
    await waitFor(() => expect(within(screen.getByTestId("thread-aside")).getByTestId("thread-aside-answer").textContent)
      .toContain("One reads tabs, one spaces."));
    expect(screen.getAllByTestId("thread-aside")).toHaveLength(1);

    fireEvent.click(screen.getByTestId("thread-aside-close"));
    expect(api.dismissAside).toHaveBeenCalledWith("s1", "a1");
    act(() => {
      useThreadChatStore.getState().ingest({ seq: 3, ts_ms: Date.now(), kind: "notice", payload: { kind: "aside_dismissed", aside_id: "a1" } });
    });
    await waitFor(() => expect(screen.queryByTestId("thread-aside")).toBeNull());
  });

  it("clears the thread on /clear: no message, the conversation gone, one line left", async () => {
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
    api.sendAgentChatMessage.mockResolvedValue({ turn_id: "", session_id: "s1", cleared: true });
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
    const store = useThreadChatStore.getState();
    act(() => {
      store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "fix the login test" } });
      store.ingest({ seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" } });
      store.ingest({ seq: 3, ts_ms: 1500, kind: "assistant_text", payload: { turn_id: "t1", message_id: "m1", text: "The test passes now." } });
      store.ingest({ seq: 4, ts_ms: 4000, kind: "turn_finished", payload: { turn_id: "t1", status: "done", duration_ms: 3000, usage: null, error: null } });
    });
    expect(screen.getByText("The test passes now.")).toBeTruthy();

    const box = screen.getByTestId("thread-composer-input") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "/clear" } });
    await act(async () => { fireEvent.keyDown(box, { key: "Enter" }); });
    await waitFor(() => expect(api.sendAgentChatMessage).toHaveBeenCalled());
    expect(api.sendAgentChatMessage.mock.calls[0].slice(0, 2)).toEqual(["s1", "/clear"]);
    expect(box.value).toBe("");
    // The backend answers with the clear itself; the command is never a message.
    act(() => {
      store.ingest({ seq: 5, ts_ms: 5000, kind: "conversation_cleared", payload: {} });
      store.ingest({ seq: 6, ts_ms: 5000, kind: "session_updated", payload: { title: "", vendor_session: "", cleared_seq: 5 } });
    });
    await waitFor(() => expect(screen.queryByText("The test passes now.")).toBeNull());
    expect(screen.queryByTestId("thread-user-message")).toBeNull();
    expect(screen.queryByTestId("thread-turn")).toBeNull();
    expect(screen.getByTestId("thread-cleared").textContent).toBe("Conversation cleared");
    expect(useThreadChatStore.getState().activeSessionId).toBe("s1");
    expect(screen.queryByTestId("thread-stop")).toBeNull();
  });

  it("has nothing to clear in a thread that does not exist yet", async () => {
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.cwd).toBe("/repo"));
    const box = screen.getByTestId("thread-composer-input") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "/clear" } });
    await act(async () => { fireEvent.keyDown(box, { key: "Enter" }); });
    expect(box.value).toBe("");
    expect(api.createAgentChatSession).not.toHaveBeenCalled();
    expect(api.sendAgentChatMessage).not.toHaveBeenCalled();
    expect(screen.getByText(/What should we build in/)).toBeTruthy();
  });

  it("refreshes the thread picker after the shared Devin sign-in changes", async () => {
    render(<ThreadView onScreen />);
    await waitFor(() => expect(api.fetchAgentChatCatalog).toHaveBeenCalled());
    const before = api.fetchAgentChatCatalog.mock.calls.length;
    act(() => window.dispatchEvent(new Event("jarvis:devin-account-changed")));
    await waitFor(() => expect(api.fetchAgentChatCatalog.mock.calls.length).toBeGreaterThan(before));
  });

  it("opens the box while a Claude turn only waits for its background tasks, and sends straight to it", async () => {
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
    const store = useThreadChatStore.getState();
    act(() => {
      store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "watch the build" } });
      store.ingest({ seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" } });
      store.ingest({ seq: 3, ts_ms: 1500, kind: "assistant_text", payload: { turn_id: "t1", message_id: "m1", text: "The build runs." } });
      store.ingest({ seq: 4, ts_ms: 1600, kind: "background_wait", payload: { turn_id: "t1", tasks: ["Watch the build"] } });
    });
    const box = screen.getByTestId("thread-composer-input");
    // Only waiting on background tasks: empty box keeps Stop so the turn can
    // always end, while typing switches directly to Send (not Queue).
    await waitFor(() => expect(box.getAttribute("placeholder")).not.toBe("Queue a follow-up for when the agent is done"));
    expect(screen.getByTestId("thread-stop")).toBeTruthy();
    fireEvent.change(box, { target: { value: "also run the linter" } });
    expect(screen.queryByTestId("thread-stop")).toBeNull();
    expect(screen.getByTestId("thread-send").getAttribute("aria-label")).toBe("Send message");
    await act(async () => { fireEvent.keyDown(box, { key: "Enter" }); });
    await waitFor(() => expect(api.sendAgentChatMessage.mock.calls[0]?.[1]).toBe("also run the linter"));
    // Straight to the agent, never behind the turn.
    expect(api.sendAgentChatMessage.mock.calls[0]?.[4]).toBeUndefined();

    // The server took it into the running turn, picture included: it shows there as the person's own line.
    act(() => {
      store.ingest({ seq: 5, ts_ms: 1700, kind: "user_message", payload: {
        turn_id: "t1", steered: true, typed: "also run the linter", text: "also run the linter\n\n[composed attachment text]",
        attachments: [{ name: "shot.png", kind: "image", described_by: "none", url: "/files/shot.png" }],
      } });
    });
    const steered = screen.getByTestId("thread-steer-message");
    expect(steered.textContent).toBe("also run the linter");
    expect(within(steered).getByAltText("shot.png").getAttribute("src")).toBe("/files/shot.png");

    // The agent wakes and works again: Stop stays available and the next message waits.
    act(() => {
      store.ingest({ seq: 6, ts_ms: 1800, kind: "background_wait", payload: { turn_id: "t1", tasks: [] } });
    });
    await waitFor(() => expect(box.getAttribute("placeholder")).toBe("Queue a follow-up for when the agent is done"));
    expect(screen.getByTestId("thread-stop")).toBeTruthy();
  });

  it("queues a message typed while the agent works, with no pick to make", async () => {
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
    api.sendAgentChatMessage.mockResolvedValue({ turn_id: "", queued: true, queue_id: "q1" });
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
    const store = useThreadChatStore.getState();
    act(() => {
      store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "refactor the parser" } });
      store.ingest({ seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" } });
    });
    const box = screen.getByTestId("thread-composer-input");
    await waitFor(() => expect(box.getAttribute("placeholder")).toBe("Queue a follow-up for when the agent is done"));
    expect(screen.queryByRole("radiogroup")).toBeNull();
    fireEvent.change(box, { target: { value: "then update the docs" } });
    await act(async () => { fireEvent.keyDown(box, { key: "Enter" }); });
    await waitFor(() => expect(api.sendAgentChatMessage).toHaveBeenCalled());
    expect(api.sendAgentChatMessage.mock.calls[0]?.[1]).toBe("then update the docs");
    expect(api.sendAgentChatMessage.mock.calls[0]?.[4]).toBe("after");
  });

  it("opens a waiting message to read and rewrite it before it starts", async () => {
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
    api.fetchAgentChatQueue.mockResolvedValue({ paused: false, items: [] });
    api.editQueuedMessage.mockResolvedValue(true);
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
    const store = useThreadChatStore.getState();
    act(() => {
      store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "refactor the parser" } });
      store.ingest({ seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" } });
      store.ingest({ seq: 3, ts_ms: 1000, kind: "notice", payload: { kind: "message_queued", queue_id: "q1", text: "then update the docs" } });
    });
    expect((await screen.findByTestId("thread-queue")).textContent).toContain("1 queued");
    // Queued follow-ups stay in the queue tray above the composer, never as a notice inside the transcript.
    expect(screen.getByTestId("thread-timeline").textContent).not.toContain("then update the docs");
    fireEvent.click(screen.getByTestId("thread-queue-open"));
    const editor = screen.getByTestId("thread-queue-edit") as HTMLTextAreaElement;
    expect(editor.value).toBe("then update the docs");
    fireEvent.change(editor, { target: { value: "then update the docs and the changelog" } });
    await act(async () => { fireEvent.click(screen.getByTestId("thread-queue-save")); });
    expect(api.editQueuedMessage).toHaveBeenCalledWith("s1", "q1", "then update the docs and the changelog");
    expect(screen.queryByTestId("thread-queue-edit")).toBeNull();

    // The server's edited notice rewrites the waiting line in place.
    act(() => {
      store.ingest({ seq: 4, ts_ms: 1100, kind: "notice", payload: { kind: "message_queued", queue_id: "q1", text: "then update the docs and the changelog", edited: true } });
    });
    const rows = screen.getAllByTestId("thread-queue-item");
    expect(rows).toHaveLength(1);
    expect(rows[0]?.textContent).toContain("then update the docs and the changelog");
  });

  it("shows attached images on queued messages when collapsed and expanded, and keeps them after editing", async () => {
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
    api.fetchAgentChatQueue.mockResolvedValue({ paused: false, items: [] });
    api.editQueuedMessage.mockResolvedValue(true);
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
    const store = useThreadChatStore.getState();
    const attachment = { name: "shot.png", kind: "image", described_by: "vision", url: "/api/outputs/chat-media-1/shot.png" };
    act(() => {
      store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "refactor the parser" } });
      store.ingest({ seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" } });
      store.ingest({
        seq: 3, ts_ms: 1000, kind: "notice",
        payload: { kind: "message_queued", queue_id: "q1", text: "look at the red box", typed: "look at the red box", attachments: [attachment] },
      });
    });

    // Collapsed row shows a compact thumbnail badge.
    const badge = await screen.findByTestId("thread-queue-row-attachments");
    expect(badge.querySelector("img")?.getAttribute("src")).toBe(attachment.url);

    // Expanding shows the attachment strip above the editor and allows clearing text because the image stays.
    fireEvent.click(screen.getByTestId("thread-queue-open"));
    const thumb = screen.getByTestId("thread-queue-attachment-image");
    expect(thumb.querySelector("img")?.getAttribute("src")).toBe(attachment.url);

    const editor = screen.getByTestId("thread-queue-edit") as HTMLTextAreaElement;
    expect(editor.value).toBe("look at the red box");
    fireEvent.change(editor, { target: { value: "" } });
    expect((screen.getByTestId("thread-queue-save") as HTMLButtonElement).disabled).toBe(false);
    await act(async () => { fireEvent.click(screen.getByTestId("thread-queue-save")); });
    expect(api.editQueuedMessage).toHaveBeenCalledWith("s1", "q1", "");

    // Edited notice keeps the image and opens with empty typed text (not the filename fallback).
    act(() => {
      store.ingest({
        seq: 4, ts_ms: 1100, kind: "notice",
        payload: { kind: "message_queued", queue_id: "q1", text: "shot.png", typed: "", edited: true, attachments: [attachment] },
      });
    });
    fireEvent.click(screen.getByTestId("thread-queue-open"));
    expect((screen.getByTestId("thread-queue-edit") as HTMLTextAreaElement).value).toBe("");
    expect(screen.getByTestId("thread-queue-attachment-image").querySelector("img")?.getAttribute("src")).toBe(attachment.url);
  });

  it("puts an edit back into the box when its message started meanwhile", async () => {
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
    api.fetchAgentChatQueue.mockResolvedValue({ paused: false, items: [] });
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
    const store = useThreadChatStore.getState();
    act(() => {
      store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "refactor the parser" } });
      store.ingest({ seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" } });
      store.ingest({ seq: 3, ts_ms: 1000, kind: "notice", payload: { kind: "message_queued", queue_id: "q1", text: "draft" } });
    });
    fireEvent.click(await screen.findByTestId("thread-queue-open"));
    fireEvent.change(screen.getByTestId("thread-queue-edit"), { target: { value: "better draft" } });
    act(() => {
      store.ingest({ seq: 4, ts_ms: 1100, kind: "notice", payload: { kind: "message_dequeued", queue_id: "q1", status: "sent" } });
    });
    await waitFor(() => expect((screen.getByTestId("thread-composer-input") as HTMLTextAreaElement).value).toBe("better draft"));
    expect(screen.queryByTestId("thread-queue")).toBeNull();
  });

  it("sends a waiting message right away from its row", async () => {
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
    api.fetchAgentChatQueue.mockResolvedValue({ paused: false, items: [] });
    api.sendQueuedNow.mockResolvedValue("steered");
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
    const store = useThreadChatStore.getState();
    act(() => {
      store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "refactor the parser" } });
      store.ingest({ seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" } });
      store.ingest({ seq: 3, ts_ms: 1000, kind: "notice", payload: { kind: "message_queued", queue_id: "q1", text: "then update the docs" } });
    });
    const button = await screen.findByTestId("thread-queue-send-now");
    expect(button.textContent).toBe("Send now");
    expect(button.getAttribute("title")).toBe("Send it into the running turn now");
    fireEvent.click(button);
    await waitFor(() => expect(api.sendQueuedNow).toHaveBeenCalledWith("s1", "q1"));
  });

  it("disables queue action buttons while in flight and reports gone entries", async () => {
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
    api.fetchAgentChatQueue.mockResolvedValue({ paused: false, items: [] });
    api.sendQueuedNow.mockClear();
    api.discardQueuedMessage.mockClear();
    let resolveSend!: (value: "steered" | "next" | "gone") => void;
    api.sendQueuedNow.mockImplementation(() => new Promise((resolve) => { resolveSend = resolve; }));
    api.discardQueuedMessage.mockResolvedValue(true);
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
    const store = useThreadChatStore.getState();
    act(() => {
      store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "refactor the parser" } });
      store.ingest({ seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" } });
      store.ingest({ seq: 3, ts_ms: 1000, kind: "notice", payload: { kind: "message_queued", queue_id: "q1", text: "then update the docs" } });
    });
    const sendButton = (await screen.findByTestId("thread-queue-send-now")) as HTMLButtonElement;
    const removeButton = screen.getByTestId("thread-queue-remove") as HTMLButtonElement;
    fireEvent.click(sendButton);
    expect(sendButton.disabled).toBe(true);
    expect(removeButton.disabled).toBe(true);
    fireEvent.click(sendButton);
    expect(api.sendQueuedNow).toHaveBeenCalledTimes(1);

    await act(async () => { resolveSend("gone"); });
    await waitFor(() => expect(sendButton.disabled).toBe(false));
    expect(screen.getByRole("alert").textContent).toBeTruthy();

    fireEvent.click(removeButton);
    await waitFor(() => expect(api.discardQueuedMessage).toHaveBeenCalledWith("s1", "q1"));
  });

  it("discovers and renders sub-agents for non-Claude runners via /sessions/{id}/subagents", async () => {
    const agyCatalog: AgentChatCatalog = {
      ...CATALOG,
      providers: [
        ...CATALOG.providers,
        {
          ...CATALOG.providers[0],
          id: "antigravity", label: "Google Antigravity", family: "google", runner: "agy-cli",
          agent: "antigravity", subagent_discovery: true,
        },
      ],
    };
    api.fetchAgentChatCatalog.mockResolvedValue(agyCatalog);
    const agySession = sessionRow({ session_id: "s-agy", provider: "antigravity", vendor_session: "conv-root" });
    api.fetchAgentChatSessions.mockResolvedValue([agySession]);
    const origFetch = globalThis.fetch;
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/agent-chat/sessions/s-agy/subagents")) {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            agents: [{
              thread_id: "sub-1", parent_thread_id: "conv-root", nickname: "DeepDive Auditor",
              role: "research", path: "", prompt: "Audit code", model: "gemini-4-neon", runner: "agy-cli",
              started_ms: 1100, updated_ms: 1500, status: "running", summary: "", events: [],
            }],
          }),
        } as Response);
      }
      return origFetch(input);
    });
    vi.stubGlobal("fetch", fetchMock);
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s-agy" } });
    useThreadChatStore.setState({ catalog: agyCatalog, activeSessionId: "s-agy", activeSession: agySession, sessions: [agySession] });
    render(<ThreadView onScreen />);
    const store = useThreadChatStore.getState();
    act(() => {
      store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "spawn deepdive" } });
      store.ingest({ seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1", provider: "antigravity", model: "gemini-4-neon", effort: "high", runner: "agy-cli" } });
    });
    const dock = await screen.findByTestId("thread-subagent-dock");
    expect(dock.textContent).toContain("1 sub-agent");
    expect(dock.textContent).toContain("1 working");
    expect(useThreadSubagentsStore.getState().rows.map((r) => r.title)).toEqual(["DeepDive Auditor"]);
  });

  it("opens only the selected child, coalesces hover with click and ignores late sibling results", async () => {
    const parent = sessionRow({ session_id: "parallel", vendor_session: "vendor" });
    const child = (id: string, text = "") => ({
      thread_id: id, parent_thread_id: "vendor", nickname: "Shared name", role: "", path: "",
      prompt: "", started_ms: 1100, updated_ms: 1300, status: "done", summary: "",
      events: text ? [{ seq: 0, ts_ms: 1300, kind: "assistant_text", payload: { message_id: id, text } }] : [],
    });
    const catalog = { ...CATALOG, providers: [{ ...CATALOG.providers[0], subagent_discovery: true }] };
    api.fetchAgentChatCatalog.mockResolvedValue(catalog);
    api.fetchAgentChatSessions.mockResolvedValue([parent]);
    const requests: string[] = [];
    const replies = new Map<string, (res: Response) => void>();
    const respond = (...agents: ReturnType<typeof child>[]) => ({ ok: true, json: async () => ({ agents }) }) as Response;
    const original = globalThis.fetch;
    vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "https://local.test");
      if (url.pathname.endsWith("/parallel/context")) return Promise.resolve({ ok: true, json: async () => ({}) } as Response);
      if (!url.pathname.endsWith("/parallel/subagents")) return original(input, init);
      requests.push(url.search);
      if (url.searchParams.get("summary") === "true") return Promise.resolve(respond(child("one"), child("two")));
      return new Promise<Response>((resolve) => replies.set(url.searchParams.get("thread_id") ?? "", resolve));
    });
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: parent.session_id } });
    const recent = reduceEvents(EMPTY_TIMELINE, [
      { seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "Opening excerpt" } },
      { seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "preview" } },
      { seq: 3, ts_ms: 1100, kind: "turn_finished", payload: { turn_id: "preview", status: "done" } },
    ]).items;
    useThreadChatStore.setState({
      catalog, activeSessionId: parent.session_id, activeSession: parent, sessions: [parent],
      opening: true, recent, timeline: EMPTY_TIMELINE,
    });
    render(<ThreadView onScreen />);
    const store = useThreadChatStore.getState();
    await waitFor(() => expect(requests).toContain("?summary=true"));
    expect(screen.getByTestId("thread-user-message").textContent).toContain("Opening excerpt");
    expect(useThreadSubagentsStore.getState().rows).toHaveLength(0);
    act(() => {
      useThreadChatStore.setState({ opening: false, recent: undefined });
      store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "Parent request" } });
      store.ingest({ seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t" } });
      for (const [index, id] of ["one", "two"].entries()) {
        store.ingest({ seq: 3 + index * 2, ts_ms: 1100, kind: "tool_call", payload: {
          turn_id: "t", name: "spawn_agent", call_id: id,
          input: { items: [{ type: "text", text: "Task " + id }] },
        } });
        store.ingest({ seq: 4 + index * 2, ts_ms: 1100, kind: "subagent_started", payload: {
          turn_id: "t", agent_id: id, description: "Shared name", thread_id: id, background: true,
        } });
      }
    });
    await waitFor(() => expect(useThreadSubagentsStore.getState().rows.map((r) => r.status)).toEqual(["done", "done"]));
    const run = screen.getByTestId("thread-subagent-run");
    expect(run.hasAttribute("data-busy")).toBe(false);
    fireEvent.click(within(run).getByRole("button"));
    expect(within(run).getAllByTestId("thread-subagent-row").map((row) => row.dataset.status)).toEqual(["done", "done"]);
    fireEvent.click(within(run).getByTestId("thread-subagent-run-toggle"));
    expect(requests.every((path) => path === "?summary=true")).toBe(true);
    fireEvent.click(screen.getByTestId("thread-subagent-dock-toggle"));
    const buttons = screen.getAllByTestId("thread-subagent-row");
    fireEvent.pointerEnter(buttons[0]);
    fireEvent.pointerMove(buttons[0]);
    await waitFor(() => expect(replies.has("one")).toBe(true));
    fireEvent.click(buttons[0]);
    const text = () => within(screen.getByTestId("thread-timeline"));
    expect(text().getByTestId("thread-user-message").textContent).toContain("Task one");
    expect(requests.filter((query) => query === "?thread_id=one")).toHaveLength(1);
    act(() => useThreadSubagentsStore.getState().openAgent(parent.session_id, "two"));
    expect(text().getByTestId("thread-user-message").textContent).toContain("Task two");
    expect(text().queryByText("Task one")).toBeNull();
    await waitFor(() => expect(replies.has("two")).toBe(true));
    expect(text().queryByTestId("thread-turn")).toBeNull();
    const firstRead = replies.get("two");
    await act(async () => firstRead!({ ok: false, status: 503 } as Response));
    const retry = await within(screen.getByTestId("thread-subagent-header")).findByRole("alert");
    expect(text().getByTestId("thread-user-message").textContent).toContain("Task two");
    expect(text().queryByTestId("thread-turn")).toBeNull();
    fireEvent.click(within(retry).getByRole("button"));
    await waitFor(() => expect(replies.get("two")).not.toBe(firstRead));
    // A legacy endpoint may return every child even when one was requested.
    await act(async () => replies.get("two")!(respond(child("one", "Wrong answer"), child("two", "Right answer"))));
    expect(await text().findByText("Right answer")).toBeTruthy();
    await act(async () => replies.get("one")!(respond(child("one", "Late answer"))));
    expect(text().queryByText(/Wrong answer|Late answer/)).toBeNull();
    expect(text().getAllByTestId("thread-user-message")).toHaveLength(1);
    expect(text().getByTestId("thread-user-message").textContent).toContain("Task two");
  });

  describe("overview", () => {
    /** The open thread s1 with one finished turn; `width` is what its column measures. */
    function openThread(width: number, column?: { projectId: string; sessionId: string }) {
      vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(width);
      vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(900);
      useIdeSidePanelStore.setState({ open: false });
      useThreadOverviewStore.setState({ hidden: false });
      useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
      api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
      useIdeThreadsStore.setState({ projectOf: { s1: "p1" } });
      useThreadChatStore.setState({ sessions: [sessionRow()] });
      render(<ThreadView onScreen column={column as never} />);
      const store = useThreadChatStore.getState();
      act(() => {
        store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "fix the login test" } });
        store.ingest({ seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" } });
        store.ingest({ seq: 3, ts_ms: 1100, kind: "tool_call", payload: { turn_id: "t1", call_id: "c1", name: "Edit", input: { file_path: "/repo/src/login.ts", old_string: "a", new_string: "b" } } });
        store.ingest({ seq: 4, ts_ms: 1200, kind: "tool_result", payload: { turn_id: "t1", call_id: "c1", output: "ok", is_error: false, duration_ms: 100 } });
        store.ingest({ seq: 5, ts_ms: 1500, kind: "assistant_text", payload: { turn_id: "t1", message_id: "m1", text: "The test passes now." } });
        store.ingest({ seq: 6, ts_ms: 4000, kind: "turn_finished", payload: { turn_id: "t1", status: "done", duration_ms: 3000, usage: null, error: null } });
      });
    }

    afterEach(() => {
      vi.restoreAllMocks();
      useIdeSidePanelStore.setState({ open: false });
      useThreadOverviewStore.setState({ hidden: false });
    });

    it("stands beside the conversation while no side panel is open, with what the thread's agent edited", async () => {
      openThread(1600);
      const card = await screen.findByTestId("thread-overview");
      expect(card.getAttribute("data-floating")).toBeNull();
      expect(within(card).getByTestId("thread-overview-file").textContent).toContain("login.ts");
      expect(screen.getByTestId("thread-header-overview").getAttribute("aria-pressed")).toBe("true");
    });

    it("gives way as soon as a side panel opens, and comes back when it closes", async () => {
      openThread(1600);
      await screen.findByTestId("thread-overview");
      act(() => useIdeSidePanelStore.getState().openTab("files"));
      expect(screen.queryByTestId("thread-overview")).toBeNull();
      expect(screen.queryByTestId("thread-header-overview")).toBeNull();
      act(() => useIdeSidePanelStore.getState().setOpen(false));
      expect(screen.getByTestId("thread-overview")).toBeTruthy();
    });

    it("opens the side panel from an entry and so makes room for it", async () => {
      openThread(1600);
      fireEvent.click(within(await screen.findByTestId("thread-overview")).getByTestId("thread-overview-git"));
      fireEvent.click(await screen.findByTestId("thread-overview-open-git-tab"));
      expect(useIdeSidePanelStore.getState()).toMatchObject({ open: true, active: "git" });
      expect(screen.queryByTestId("thread-overview")).toBeNull();
    });

    it("folds away for every thread from the title bar, and the choice is kept", async () => {
      openThread(1600);
      await screen.findByTestId("thread-overview");
      fireEvent.click(screen.getByTestId("thread-header-overview"));
      expect(screen.queryByTestId("thread-overview")).toBeNull();
      expect(localStorage.getItem(THREAD_OVERVIEW_HIDDEN_KEY)).toBe("1");
      expect(screen.getByTestId("thread-header-overview").getAttribute("aria-pressed")).toBe("false");
      fireEvent.click(screen.getByTestId("thread-header-overview"));
      expect(screen.getByTestId("thread-overview")).toBeTruthy();
      expect(localStorage.getItem(THREAD_OVERVIEW_HIDDEN_KEY)).toBe("0");
    });

    it("moves the conversation and the box over only in a column too narrow to keep them centred", async () => {
      openThread(1000);
      await screen.findByTestId("thread-overview");
      expect((screen.getByTestId("thread-timeline") as HTMLElement).style.paddingRight).toBe("312px");
    });

    it("opens over the conversation from the title bar where the column is too narrow, and closes on a press elsewhere", async () => {
      openThread(700);
      await screen.findByTestId("thread-header-overview");
      expect(screen.queryByTestId("thread-overview")).toBeNull();
      fireEvent.click(screen.getByTestId("thread-header-overview"));
      expect(screen.getByTestId("thread-overview").getAttribute("data-floating")).toBe("true");
      // Lying over the conversation, it moves nothing.
      expect(["", "0px"]).toContain((screen.getByTestId("thread-timeline") as HTMLElement).style.paddingRight);
      fireEvent.pointerDown(screen.getByTestId("thread-composer-input"));
      expect(screen.queryByTestId("thread-overview")).toBeNull();
      // The choice to keep the card beside a wide column is not touched by a look in a narrow one.
      expect(localStorage.getItem(THREAD_OVERVIEW_HIDDEN_KEY)).toBeNull();
    });

    it("stays out of a thread that has nothing yet", async () => {
      vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(1600);
      render(<ThreadView onScreen />);
      await waitFor(() => expect(useThreadChatStore.getState().draft.provider).toBe("claude-api"));
      expect(screen.queryByTestId("thread-overview")).toBeNull();
      expect(screen.queryByTestId("thread-header-overview")).toBeNull();
    });
  });
});

describe("ThreadTree", () => {
  // These read a project's own rows: its folder is open, the thread view is what the
  // main area shows, and the store holds the projects (the list reads them itself only
  // while no coding view does). The same threads also stand under "Recent".
  beforeEach(() => {
    localStorage.setItem("jarvis.ide.threadExpansion.v2", JSON.stringify({ p1: true }));
    useEventStore.setState({ activeSection: "agentic-ide" });
    useIdeProjectsStore.setState({ viewLive: true });
  });
  afterEach(() => useEventStore.setState({ activeSection: "chats" }));
  const own = () => within(screen.getByTestId("thread-project-p1"));

  it("lists a project's threads by the CLI's own title with the agent's mark", async () => {
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow({ cli_title: "Fix login test" }), sessionRow({ session_id: "s2", cwd: "/elsewhere", title: "stray" })]);
    render(<ThreadTree />);
    await waitFor(() => expect(own().getByText("Fix login test")).toBeTruthy());
    expect(screen.queryByText("stray")).toBeNull();
    fireEvent.click(own().getByText("Fix login test"));
    expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: "s1" });
    fireEvent.click(screen.getByTestId("thread-new-p1"));
    expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: null });
  });

  it("searches the threads by title at once and by message from the server", async () => {
    api.fetchAgentChatSessions.mockResolvedValue([
      sessionRow({ cli_title: "Fix login test", updated_ms: 5 }),
      sessionRow({ session_id: "s2", title: "Header polish", updated_ms: 9 }),
      sessionRow({ session_id: "s3", cwd: "/elsewhere", title: "stray login" }),
    ]);
    api.searchAgentChatSessions.mockResolvedValue([
      { session_id: "s2", snippet: "the login button moves left", seq: 4, kind: "user_message", ts_ms: 9, matches: 2,
        title_match: false, title: "Header polish", cwd: "/repo", updated_ms: 9 },
      { session_id: "s3", snippet: "login elsewhere", seq: 1, kind: "user_message", ts_ms: 1, matches: 1,
        title_match: false, title: "stray login", cwd: "/elsewhere", updated_ms: 1 },
    ]);
    render(<ThreadTree />);
    await waitFor(() => expect(own().getByText("Fix login test")).toBeTruthy());

    act(() => useThreadSearchStore.getState().setOpen(true));
    const dialog = await screen.findByTestId("thread-search");
    // Empty, it lists the newest threads of the sidebar's projects.
    expect(within(dialog).getByTestId("thread-search-row-s2")).toBeTruthy();
    expect(within(dialog).queryByTestId("thread-search-row-s3")).toBeNull();

    fireEvent.change(within(dialog).getByTestId("thread-search-input"), { target: { value: "login" } });
    expect(within(dialog).getByTestId("thread-search-row-s1")).toBeTruthy();
    await waitFor(() => expect(within(dialog).getByTestId("thread-search-row-s2").textContent).toContain("the login button moves left"));
    expect(api.searchAgentChatSessions).toHaveBeenCalledWith("login", expect.anything());
    // A hit outside every project is not listed, as in the sidebar.
    expect(within(dialog).queryByTestId("thread-search-row-s3")).toBeNull();

    fireEvent.click(within(dialog).getByTestId("thread-search-row-s2"));
    expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: "s2" });
    await waitFor(() => expect(screen.queryByTestId("thread-search")).toBeNull());
  });

  it("archives a thread from its menu and brings it back from the project's archive", async () => {
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow({ cli_title: "Fix login test" })]);
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    render(<ThreadTree />);
    await waitFor(() => expect(own().getByText("Fix login test")).toBeTruthy());
    fireEvent.contextMenu(screen.getByTestId("thread-row-s1"));
    fireEvent.click(screen.getByRole("menuitem", { name: /Archive/ }));
    expect(screen.queryByTestId("thread-row-s1")).toBeNull();
    expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: null });
    expect(JSON.parse(localStorage.getItem("jarvis.agenticIde.threadArchived.v1") ?? "{}")).toHaveProperty("s1");

    fireEvent.click(screen.getByTestId("thread-archived-p1"));
    fireEvent.click(screen.getByRole("button", { name: "Restore Fix login test" }));
    expect(screen.getByTestId("thread-row-s1")).toBeTruthy();
    expect(screen.queryByTestId("thread-archived-p1")).toBeNull();
  });

  it("lists a team thread once and keeps its members out of the thread list", async () => {
    teams.rows = [{ team_id: "t1", title: "Add a retry", cwd: "/repo", mode: "peers", state: "needs_input", phase: "review", reason: "", created_ms: 1, updated_ms: 2, members: [] }];
    api.fetchAgentChatSessions.mockResolvedValue([
      sessionRow({ cli_title: "Fix login test" }),
      sessionRow({ session_id: "s2", cli_title: "Add a retry · Claude", team_id: "t1" }),
    ]);
    try {
      render(<ThreadTree />);
      await waitFor(() => expect(own().getByText("Fix login test")).toBeTruthy());
      expect(screen.queryByText("Add a retry · Claude")).toBeNull();
      fireEvent.click(screen.getByTestId("team-thread-row-t1"));
      expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: null, team: "t1" });
      expect(screen.getByTestId("team-thread-row-t1").getAttribute("aria-current")).toBe("page");
      // The ordinary thread is no longer the one on screen.
      expect(own().getByText("Fix login test").closest("button")?.getAttribute("aria-current")).toBeNull();
      fireEvent.click(screen.getByTestId("team-thread-new-p1"));
      expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: null, team: "new" });
    } finally {
      teams.rows = [];
    }
  });

  it("leads from a member's own thread back to its team, and keeps the team marked meanwhile", async () => {
    teams.rows = [{ team_id: "t1", title: "Add a retry", cwd: "/repo", mode: "peers", state: "running", phase: "review", reason: "", created_ms: 1, updated_ms: 2, members: [] }];
    const member = sessionRow({ session_id: "s2", cli_title: "Add a retry · Claude", team_id: "t1" });
    api.fetchAgentChatSessions.mockResolvedValue([member]);
    try {
      useIdeThreadsStore.getState().openMemberThread("s2", "p1", "t1");
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      render(<QueryClientProvider client={client}><ThreadTree /><ThreadView onScreen /></QueryClientProvider>);
      const back = await screen.findByTestId("thread-back-to-team");
      expect(back.textContent).toContain("Add a retry");
      expect(screen.getByTestId("team-thread-row-t1").getAttribute("aria-current")).toBe("page");
      fireEvent.click(within(back).getByRole("button"));
      expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: null, team: "t1" });
    } finally {
      teams.rows = [];
    }
  });

  it("lists the open thread's sub-agents under it as threads that open, nest and fold", async () => {
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow({ cli_title: "Fix login test" })]);
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    useThreadSubagentsStore.setState({ open: null });
    useThreadSubagentsStore.getState().publish("s1", [
      { id: "a1", parentId: null, depth: 0, title: "Explore the auth code", agentType: "Explore", model: "Haiku 5.5", status: "running", waiting: false },
      { id: "a2", parentId: "a1", depth: 1, title: "Read the tests", agentType: "", model: "", status: "done", waiting: false },
    ]);
    render(<ThreadTree />);
    await waitFor(() => expect(own().getByText("Fix login test")).toBeTruthy());
    const rows = own().getAllByTestId("thread-tree-subagent");
    expect(rows.map((row) => row.textContent)).toEqual(["Explore the auth codeWorking", "Read the testsDone"]);
    expect(rows.map((row) => row.getAttribute("data-status"))).toEqual(["running", "done"]);
    expect(rows[1].style.paddingLeft).toBe("46px");

    fireEvent.click(rows[1]);
    expect(useThreadSubagentsStore.getState().open).toEqual({ sessionId: "s1", id: "a2" });
    expect(own().getAllByTestId("thread-tree-subagent")[1].getAttribute("aria-current")).toBe("page");
    expect(own().getByText("Fix login test").closest("button")?.getAttribute("aria-current")).toBe("true");

    // The thread's own row leads back to the main conversation.
    fireEvent.click(own().getByText("Fix login test"));
    expect(useThreadSubagentsStore.getState().open).toBeNull();

    fireEvent.click(own().getByTestId("thread-subagents-fold"));
    expect(own().queryAllByTestId("thread-tree-subagent")).toHaveLength(0);
    fireEvent.click(own().getByTestId("thread-subagents-fold"));
    expect(own().getAllByTestId("thread-tree-subagent")).toHaveLength(2);
  });

  it("shows no sub-agent rows for a thread that is not the one on screen", async () => {
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow({ cli_title: "Fix login test" })]);
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: null } });
    useThreadSubagentsStore.getState().publish("s1", [
      { id: "a1", parentId: null, depth: 0, title: "Explore", agentType: "", model: "", status: "running", waiting: false },
    ]);
    render(<ThreadTree />);
    await waitFor(() => expect(own().getByText("Fix login test")).toBeTruthy());
    expect(screen.queryByTestId("thread-tree-subagents")).toBeNull();
    expect(screen.queryByTestId("thread-subagents-fold")).toBeNull();
  });

  it("starts a thread or a team in the project in view, and leads every thread with its agent's logo", async () => {
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow({ cli_title: "Fix login test" })]);
    render(<ThreadTree />);
    await waitFor(() => expect(own().getByText("Fix login test")).toBeTruthy());
    const row = screen.getByTestId("thread-row-s1");
    const mark = await waitFor(() => within(row).getByTestId("agent-mark-claude"));
    const title = within(row).getByText("Fix login test");
    expect(mark.compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    act(() => startCodingChat());
    expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: null });
    act(() => startTeamChat());
    expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: null, team: "new" });
  });

  it("names what a thread's agent asks of the person (an answer, an approval), in place of its spinner", async () => {
    api.fetchAgentChatSessions.mockResolvedValue([
      sessionRow({ session_id: "s1", cli_title: "Asks", running: true, pending_questions: ["q1"] }),
      sessionRow({ session_id: "s2", cli_title: "Needs an OK", running: true, pending_approvals: ["a1"] }),
      sessionRow({ session_id: "s3", cli_title: "Works", running: true, pending_questions: [] }),
    ]);
    render(<ThreadTree />);
    await waitFor(() => expect(own().getByText("Asks")).toBeTruthy());
    const mark = (id: string) => within(screen.getByTestId(`thread-row-${id}`));
    // The word stands in the row; the full sentence is on its hover.
    expect(mark("s1").getByText("Needs answer").getAttribute("title")).toBe("Waiting for your answer");
    expect(mark("s1").queryByRole("img", { name: "Working" })).toBeNull();
    expect(mark("s2").getByText("Needs approval").getAttribute("title")).toBe("Waiting for your approval");
    expect(mark("s3").getByRole("img", { name: "Working" })).toBeTruthy();
    expect(mark("s3").queryByText("Needs answer")).toBeNull();
  });

  it("lists threads newest first and folds the rest behind Show more in stages", async () => {
    // Stamps 0..22 in a shuffled order, so the list has to sort them itself.
    api.fetchAgentChatSessions.mockResolvedValue(Array.from({ length: 23 }, (_, index) =>
      sessionRow({ session_id: `s${index}`, cli_title: `Thread ${index}`, updated_ms: (index * 7) % 23 })));
    render(<ThreadTree />);
    const stamps = () => screen.queryAllByTestId(/^thread-row-s\d+$/)
      .map((row) => (Number(row.getAttribute("data-testid")?.slice("thread-row-s".length)) * 7) % 23);
    const all = Array.from({ length: 23 }, (_, index) => 22 - index);
    await waitFor(() => expect(stamps()).toEqual(all.slice(0, 3)));
    fireEvent.click(screen.getByRole("button", { name: "Show 20 more" }));
    expect(stamps()).toEqual(all.slice(0, 5));
    fireEvent.click(screen.getByRole("button", { name: "Show 18 more" }));
    expect(stamps()).toEqual(all.slice(0, 15));
    fireEvent.click(screen.getByRole("button", { name: "Show 8 more" }));
    expect(stamps()).toEqual(all);
  });

  it("draws a day line where the threads cross into an earlier day, and none over today's", async () => {
    const now = Date.now();
    const yesterday = new Date(now);
    yesterday.setDate(yesterday.getDate() - 1);
    yesterday.setHours(12, 0, 0, 0);
    api.fetchAgentChatSessions.mockResolvedValue([
      sessionRow({ session_id: "s1", cli_title: "Today A", updated_ms: now }),
      sessionRow({ session_id: "s2", cli_title: "Yesterday A", updated_ms: yesterday.getTime() }),
      sessionRow({ session_id: "s3", cli_title: "Yesterday B", updated_ms: yesterday.getTime() - 1 }),
    ]);
    render(<ThreadTree />);
    await waitFor(() => expect(own().getByText("Yesterday A")).toBeTruthy());
    const lines = screen.getAllByTestId("thread-day-line");
    expect(lines.map((line) => line.getAttribute("aria-label"))).toEqual(["Yesterday"]);
    const before = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
    expect(before(screen.getByTestId("thread-row-s1"), lines[0])).toBe(true);
    expect(before(lines[0], screen.getByTestId("thread-row-s2"))).toBe(true);
  });
});

describe("changing the coding agent of a started thread", () => {
  const second = {
    ...CATALOG.providers[0], id: "openai-codex", label: "Second agent", runner: "codex-cli", agent: "codex",
    permission_modes: [{ id: "full-access", label: "Full access", description: "" }], default_permission_mode: "full-access",
  };

  async function openStartedThread(row: Partial<AgentChatSession> = {}) {
    api.fetchAgentChatCatalog.mockResolvedValue({ ...CATALOG, providers: [CATALOG.providers[0], second] });
    api.fetchAgentChatSessions.mockResolvedValue([sessionRow(row)]);
    useThreadChatStore.getState().newChat();
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    render(<ThreadView onScreen />);
    await waitFor(() => expect(useThreadChatStore.getState().activeSession?.session_id).toBe("s1"));
    await waitFor(() => expect(useThreadChatStore.getState().providerById("openai-codex")).toBeTruthy());
    act(() => {
      const store = useThreadChatStore.getState();
      store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "fix the login test" } });
      store.ingest({ seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" } });
    });
  }

  const finishTurn = () => act(() => {
    useThreadChatStore.getState().ingest({ seq: 3, ts_ms: 2000, kind: "turn_finished", payload: { turn_id: "t1", status: "done", duration_ms: 1000, usage: null, error: null } });
  });

  it("offers every agent once the turn is over, and only the thread's own while it runs", async () => {
    await openStartedThread();
    expect(picker.props?.lockedProvider).toBe("claude-api");
    finishTurn();
    expect(picker.props?.lockedProvider).toBeNull();
  });

  it("keeps a team member on the agent its team runs it on", async () => {
    await openStartedThread({ team_id: "team-1" });
    finishTurn();
    expect(picker.props?.lockedProvider).toBe("claude-api");
  });

  it("leaves the access mode to the app, so the pick never widens it", async () => {
    await openStartedThread();
    finishTurn();
    api.switchAgentChatRunner.mockResolvedValue({ session: sessionRow({ provider: "openai-codex", permission_mode: "default" }) });
    await act(async () => { picker.props?.onPick("openai-codex", ""); });
    // The switch names the agent and the model, never an access mode.
    await waitFor(() => expect(api.switchAgentChatRunner).toHaveBeenCalledWith("s1", "openai-codex", expect.any(String)));
    expect(api.patchAgentChatSession).not.toHaveBeenCalled();
  });
});


describe("ThreadView switching smoothness", () => {
  it("swaps between cached threads before paint and preserves overview layout when hidden at 0x0", async () => {
    let width = 1600;
    let height = 900;
    let observerCallback: ResizeObserverCallback | null = null;
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(() => width);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(() => height);
    vi.stubGlobal("ResizeObserver", class {
      constructor(cb: ResizeObserverCallback) { observerCallback = cb; }
      observe() {}
      unobserve() {}
      disconnect() {}
    });

    const first = sessionRow({ session_id: "s1", title: "First chat" });
    const second = sessionRow({ session_id: "s2", title: "Second chat" });
    useThreadChatStore.setState({ sessions: [first, second] });
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
    useIdeSidePanelStore.setState({ open: false });

    const view = render(<ThreadView onScreen />);
    const store = useThreadChatStore.getState();
    act(() => {
      store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "hello from first" } });
    });
    expect(screen.getByText("hello from first")).toBeTruthy();
    expect(screen.getByTestId("thread-overview")).toBeTruthy();

    // Switch to second thread, populate it, then switch back to first:
    // `useLayoutEffect` opens the cached session synchronously before paint.
    act(() => { useIdeThreadsStore.getState().openThread("s2", "p1"); });
    act(() => {
      useThreadChatStore.getState().ingest({ seq: 1, ts_ms: 2000, kind: "user_message", payload: { text: "hello from second" } });
    });
    expect(screen.getByText("hello from second")).toBeTruthy();

    act(() => { useIdeThreadsStore.getState().openThread("s1", "p1"); });
    expect(useThreadChatStore.getState().activeSessionId).toBe("s1");
    expect(screen.getByText("hello from first")).toBeTruthy();

    // Hiding the view via display:none emits a 0x0 resize; it must be ignored
    // so returning to Chat does not collapse and pop the overview card back in.
    width = 0;
    height = 0;
    act(() => {
      view.rerender(<ThreadView onScreen={false} />);
      observerCallback?.([], {} as ResizeObserver);
    });
    expect(screen.getByTestId("thread-overview")).toBeTruthy();
  });

  it("forks the chat at a finished answer from the bottom action bar and opens the forked thread in the sidebar", async () => {
    const src = sessionRow({ session_id: "s1", title: "Login work" });
    const forked = sessionRow({ session_id: "s-fork", title: "Login work", forked_from: "s1" });
    api.fetchAgentChatSessions.mockResolvedValue([forked, src]);
    const origFetch = globalThis.fetch;
    const forkCalls: Array<{ url: string; body: Record<string, unknown> }> = [];
    vi.stubGlobal("fetch", vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/agent-chat/sessions/s1/fork" && init?.method === "POST") {
        forkCalls.push({ url, body: JSON.parse(String(init.body ?? "{}")) as Record<string, unknown> });
        return Promise.resolve(new Response(JSON.stringify(forked), { status: 201, headers: { "Content-Type": "application/json" } }));
      }
      return origFetch(input, init);
    }));
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" }, projectOf: {} });
    useThreadChatStore.setState({ activeSessionId: "s1", activeSession: src, sessions: [src] });
    render(<ThreadView onScreen />);
    const store = useThreadChatStore.getState();
    act(() => {
      store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "Check login" } });
      store.ingest({ seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" } });
      store.ingest({ seq: 3, ts_ms: 1500, kind: "assistant_text", payload: { turn_id: "t1", message_id: "m1", text: "Looks good." } });
      store.ingest({ seq: 4, ts_ms: 2000, kind: "turn_finished", payload: { turn_id: "t1", status: "done", duration_ms: 1000, usage: null, error: null } });
    });

    const forkBtn = await screen.findByTestId("thread-fork-turn");
    fireEvent.click(forkBtn);
    const forkHere = await screen.findByTestId("thread-fork-here");
    fireEvent.click(forkHere);

    await waitFor(() => expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: "s-fork" }));
    expect(forkCalls).toEqual([{ url: "/api/agent-chat/sessions/s1/fork", body: { worktree: false, title: "Login work", up_to_turn_id: "t1" } }]);
    expect(useIdeThreadsStore.getState().projectOf["s-fork"]).toBe("p1");
    expect(useThreadChatStore.getState().sessions.find((row) => row.session_id === "s-fork")?.forked_from).toBe("s1");
  });

  it("allows forking an earlier completed turn into a new worktree while a newer turn is running", async () => {
    const src = sessionRow({ session_id: "s1", title: "Login work", running: true });
    const forked = sessionRow({ session_id: "s-fork", title: "Login work", forked_from: "s1", cwd: "C:/repo/.worktrees/login-work" });
    const toasts = vi.spyOn(useEventStore.getState(), "pushToast");
    api.fetchAgentChatSessions.mockResolvedValue([forked, src]);
    const origFetch = globalThis.fetch;
    const forkCalls: Array<{ url: string; body: Record<string, unknown> }> = [];
    vi.stubGlobal("fetch", vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/agent-chat/sessions/s1/fork" && init?.method === "POST") {
        forkCalls.push({ url, body: JSON.parse(String(init.body ?? "{}")) as Record<string, unknown> });
        return Promise.resolve(new Response(JSON.stringify({ ...forked, not_restored: ["docs/a.key"] }), { status: 201, headers: { "Content-Type": "application/json" } }));
      }
      return origFetch(input, init);
    }));
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" }, projectOf: {} });
    useThreadChatStore.setState({ activeSessionId: "s1", activeSession: src, sessions: [src] });
    render(<ThreadView onScreen />);
    const store = useThreadChatStore.getState();
    act(() => {
      store.ingest({ seq: 1, ts_ms: 1000, kind: "user_message", payload: { text: "Setup repo" } });
      store.ingest({ seq: 2, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" } });
      store.ingest({ seq: 3, ts_ms: 1500, kind: "assistant_text", payload: { turn_id: "t1", message_id: "m1", text: "Repo ready." } });
      store.ingest({ seq: 4, ts_ms: 2000, kind: "turn_finished", payload: { turn_id: "t1", status: "done", duration_ms: 1000, usage: null, error: null } });
      store.ingest({ seq: 5, ts_ms: 2010, kind: "checkpoint_created", payload: { turn_id: "t1", ref: "refs/dodaios/checkpoints/s1/turn-t1", commit: "abc123", files_changed: 2 } });
      store.ingest({ seq: 6, ts_ms: 3000, kind: "user_message", payload: { text: "Do marketing" } });
      store.ingest({ seq: 7, ts_ms: 3000, kind: "turn_started", payload: { turn_id: "t2", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" } });
    });

    const forkBtn = (await screen.findByTestId("thread-fork-turn")) as HTMLButtonElement;
    const revertBtn = (await screen.findByTestId("thread-revert-turn")) as HTMLButtonElement;
    // Earlier completed turn can be forked while t2 runs, while destructive revert stays locked.
    expect(forkBtn.disabled).toBe(false);
    expect(revertBtn.disabled).toBe(true);

    fireEvent.click(forkBtn);
    const items = await screen.findAllByRole("menuitem");
    expect(items[0]?.getAttribute("data-testid")).toBe("thread-fork-worktree");
    fireEvent.click(items[0]!);

    await waitFor(() => expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: "s-fork" }));
    expect(forkCalls).toEqual([{ url: "/api/agent-chat/sessions/s1/fork", body: { worktree: true, title: "Login work", up_to_turn_id: "t1" } }]);
    expect(toasts).toHaveBeenCalledWith("warning", "Not restored, behind this repository's own content filter or marked as unchanged in Git: docs/a.key");
  });
});
