import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentChatCatalog, AgentChatSession } from "@/lib/agentChatApi";
import type { IdeProject } from "@/lib/agenticIdeApi";
import { useEventStore } from "@/store/events";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";

const api = vi.hoisted(() => ({
  fetchAgentChatCatalog: vi.fn(),
  fetchAgentConnections: vi.fn(),
  fetchProviderHealth: vi.fn(),
  fetchAgentChatSessions: vi.fn(),
  createAgentChatSession: vi.fn(),
  sendAgentChatMessage: vi.fn(),
  patchAgentChatSession: vi.fn(),
  fetchTypeahead: vi.fn(),
}));
const siblings = vi.hoisted(() => ({ startSibling: vi.fn(), fetchSiblingAccess: vi.fn() }));
const git = vi.hoisted(() => ({ inspectGit: vi.fn(), prepareGit: vi.fn() }));
vi.mock("@/lib/agentChatApi", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/agentChatApi")>()), ...api }));
vi.mock("@/lib/threadSiblingsApi", () => siblings);
vi.mock("@/lib/gitApi", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/gitApi")>()), ...git }));
vi.mock("@/lib/teamThreadsApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/teamThreadsApi")>()),
  useTeamThreads: () => ({ data: [] }),
}));

import { ThreadColumns } from "./ThreadColumns";
import { ThreadView } from "./ThreadView";
import { useThreadChatStore } from "./threadModel";

const provider = (id: string, agent: string, label: string, models: [string, string][]) => ({
  id, label, agent, family: agent, runner: `${agent}-cli`, models_source: "curated",
  curated_models: models.map(([model, name]) => ({ id: model, label: name })), default_model: "", keyless: false, native_resume: true,
  effort_levels: ["low", "high"], default_effort: "high", permission_modes: [{ id: "default", label: "Ask first", description: "" }],
  default_permission_mode: "default", cli_installed: true, typeahead: [],
});
const CATALOG = {
  default_cwd: "/home", shell: "bash", selection: null,
  providers: [
    provider("claude-api", "claude", "Anthropic Claude", [["opus", "Opus 5.6"], ["sonnet", "Sonnet 5.6"]]),
    provider("openai-codex", "codex", "Codex", [["gpt", "GPT-6.2 Astra"]]),
  ],
} as unknown as AgentChatCatalog;
const project = { id: "p1", path: "/repo", name: "App", color: null, pinned: false, archived: false, scratch: false,
  created_at: 0, last_opened_at: 0, exists: true, chats: 0, workspaces: [] } as IdeProject;
const row = (id: string, extra: Partial<AgentChatSession> = {}): AgentChatSession => ({
  session_id: id, title: "Fix the login", provider: "claude-api", model: "opus", effort: "high", cwd: `/repo/.worktrees/${id}`,
  permission_mode: "default", surface: "agent", vendor_session: null, created_ms: 1, updated_ms: 2, message_count: 1, preview: "", ...extra,
});

class QuietSocket {
  onopen = null; onmessage = null; onclose = null; onerror = null;
  close() { /* nothing to close */ }
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal("WebSocket", QuietSocket);
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  Element.prototype.scrollIntoView ??= () => {};
  api.fetchAgentChatCatalog.mockReset().mockResolvedValue(CATALOG);
  api.fetchAgentConnections.mockReset().mockResolvedValue([]);
  api.fetchProviderHealth.mockReset().mockResolvedValue([]);
  api.fetchAgentChatSessions.mockReset().mockResolvedValue([]);
  api.createAgentChatSession.mockReset().mockResolvedValue(row("first"));
  api.sendAgentChatMessage.mockReset().mockResolvedValue({ turn_id: "t1" });
  api.patchAgentChatSession.mockReset().mockResolvedValue(row("first"));
  api.fetchTypeahead.mockReset().mockResolvedValue({ trigger: "/", items: [], truncated: false });
  git.inspectGit.mockReset().mockResolvedValue({ is_repo: true, branch: "main", default_branch: "main", branches: [], changes: [], remotes: [] });
  git.prepareGit.mockReset().mockResolvedValue({ folder: "/repo/.worktrees/first", branch: "agent/first", message: "" });
  siblings.startSibling.mockReset().mockImplementation(async (_first: string, input: { model: string }) => row(`also-${input.model}`));
  siblings.fetchSiblingAccess.mockReset().mockResolvedValue({
    "openai-codex": { label: "Full access", description: "Nothing asks.", more: true },
    "claude-api": { label: "Ask first", description: "Edits wait for you.", more: false },
  });
  useEventStore.setState({ toasts: [] });
  useIdeProjectsStore.setState({ projects: [project], activeWorkspaceId: null, loaded: true });
  useIdeThreadsStore.setState({ layout: "threads", selection: { projectId: "p1", sessionId: null }, projectOf: {}, seen: {}, archived: {}, focusNonce: 0, split: [], mainAt: 0, maxColumns: 4 });
  useThreadChatStore.getState().newChat();
  useThreadChatStore.setState({ outbox: [], catalog: null });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function pick(agent: string, model: string) {
  fireEvent.click(await screen.findByTestId("thread-also-add"));
  const panel = await screen.findByTestId("thread-also-add-panel");
  fireEvent.click(within(panel).getByTestId(`composer-model-rail-${agent}`));
  fireEvent.click(await within(panel).findByText(model));
}

async function write(text: string) {
  fireEvent.change(screen.getByTestId("thread-composer-input"), { target: { value: text } });
  await act(async () => { fireEvent.click(screen.getByTestId("thread-send")); });
}

const toasts = () => useEventStore.getState().toasts.map((toast) => [toast.kind, toast.message]);

describe("one first message for several models", () => {
  it("gives every model the message in its own worktree and opens the threads side by side", async () => {
    render(<ThreadView onScreen />);
    await pick("openai-codex", "GPT-6.2 Astra");
    await pick("claude-api", "Sonnet 5.6");
    await waitFor(() => expect(screen.getAllByTestId("thread-also-model").map((chip) => chip.textContent)).toEqual(["GPT-6.2 AstraFull access", "Sonnet 5.6Ask first"]));
    // Several agents in one folder would write over each other.
    const worktree = screen.getByTestId("thread-worktree-toggle") as HTMLButtonElement;
    expect([worktree.getAttribute("aria-pressed"), worktree.disabled]).toEqual(["true", true]);

    await write("Fix the login");
    await waitFor(() => expect(siblings.startSibling).toHaveBeenCalledTimes(2));
    expect(git.prepareGit).toHaveBeenCalledWith("/repo", { mode: "new_worktree", branch: "", base: "" });
    expect(api.createAgentChatSession).toHaveBeenCalledTimes(1);
    expect(siblings.startSibling.mock.calls).toEqual([
      ["first", { provider: "openai-codex", model: "gpt", folder: "/repo", base: "", text: "Fix the login", attachments: [] }],
      ["first", { provider: "claude-api", model: "sonnet", folder: "/repo", base: "", text: "Fix the login", attachments: [] }],
    ]);
    await waitFor(() => expect(useIdeThreadsStore.getState().split.map((thread) => thread.sessionId)).toEqual(["also-gpt", "also-sonnet"]));
    expect(useIdeThreadsStore.getState().selection.sessionId).toBe("first");
    expect(useIdeThreadsStore.getState().projectOf).toMatchObject({ "also-gpt": "p1", "also-sonnet": "p1" });
    expect(toasts()).toContainEqual(["info", "Also starting: GPT-6.2 Astra, Sonnet 5.6"]);
    expect(screen.queryByTestId("thread-also")).toBeNull();
  });

  it("says beforehand when a model asks less than the first one", async () => {
    render(<ThreadView onScreen />);
    await pick("openai-codex", "GPT-6.2 Astra");
    const access = await screen.findByText("Full access");
    const [first, providers] = siblings.fetchSiblingAccess.mock.calls[0];
    expect([first, providers]).toMatchObject([{ provider: "claude-api", permissionMode: "default" }, ["openai-codex"]]);
    expect(access.title).toContain("asks less");
    expect(access.title).toContain("Nothing asks.");
    expect(access.className).toContain("text-warning");
  });

  it("asks for both steps of a plan", async () => {
    render(<ThreadView onScreen />);
    await screen.findByTestId("thread-also-add");
    await act(async () => { await useThreadChatStore.getState().setDraft({ permissionMode: "plan", buildMode: "default" }); });
    await pick("openai-codex", "GPT-6.2 Astra");
    await waitFor(() => expect(siblings.fetchSiblingAccess.mock.lastCall?.[0]).toMatchObject({ permissionMode: "plan", buildMode: "default" }));
  });

  it("says when the access of a model could not be read", async () => {
    siblings.fetchSiblingAccess.mockRejectedValue(new Error("offline"));
    render(<ThreadView onScreen />);
    await pick("openai-codex", "GPT-6.2 Astra");
    expect((await screen.findByText("Access unknown")).className).toContain("text-warning");
  });

  it("starts no other model when the first message did not go out, and keeps the picks", async () => {
    git.prepareGit.mockRejectedValue(new Error("no commit yet"));
    render(<ThreadView onScreen />);
    await pick("openai-codex", "GPT-6.2 Astra");
    await write("Fix the login");
    await screen.findByText("no commit yet");
    expect(siblings.startSibling).not.toHaveBeenCalled();
    expect(screen.getAllByTestId("thread-also-model")).toHaveLength(1);
    expect((screen.getByTestId("thread-composer-input") as HTMLTextAreaElement).value).toBe("Fix the login");
  });

  it("starts no other model when the first one's thread exists but refuses the message", async () => {
    api.sendAgentChatMessage.mockRejectedValue(new Error("not signed in"));
    render(<ThreadView onScreen />);
    await pick("openai-codex", "GPT-6.2 Astra");
    await write("Fix the login");
    await waitFor(() => expect(api.sendAgentChatMessage).toHaveBeenCalled());
    await act(async () => { await Promise.resolve(); });
    expect(siblings.startSibling).not.toHaveBeenCalled();
    // The words come back into the project's draft, and so do the models.
    act(() => useIdeThreadsStore.getState().newThread("p1"));
    expect(await screen.findAllByTestId("thread-also-model")).toHaveLength(1);
  });

  it("gives the others the thread their message went to, not the one sent after it", async () => {
    let accept = (_sent: { turn_id: string }) => {};
    api.sendAgentChatMessage.mockImplementationOnce(() => new Promise((resolve) => { accept = resolve; }));
    render(<ThreadView onScreen />);
    await pick("openai-codex", "GPT-6.2 Astra");
    await write("Task A");
    await waitFor(() => expect(api.sendAgentChatMessage).toHaveBeenCalledTimes(1));
    api.createAgentChatSession.mockResolvedValue(row("second"));
    act(() => useIdeThreadsStore.getState().newThread("p1"));
    await write("Task B");
    await waitFor(() => expect(api.sendAgentChatMessage).toHaveBeenCalledTimes(2));
    await act(async () => { accept({ turn_id: "t1" }); });
    await waitFor(() => expect(siblings.startSibling).toHaveBeenCalled());
    for (const [first, input] of siblings.startSibling.mock.calls) expect([first, input.text]).toEqual(["first", "Task A"]);
  });

  it("sends the next new thread's message to nobody the person did not pick for it", async () => {
    let accept = (_sent: { turn_id: string }) => {};
    api.sendAgentChatMessage.mockImplementationOnce(() => new Promise((resolve) => { accept = resolve; }));
    render(<ThreadView onScreen />);
    await pick("openai-codex", "GPT-6.2 Astra");
    await write("Task A");
    await waitFor(() => expect(api.sendAgentChatMessage).toHaveBeenCalledTimes(1));
    api.createAgentChatSession.mockResolvedValue(row("second"));
    act(() => useIdeThreadsStore.getState().newThread("p1"));
    expect(screen.queryByTestId("thread-also")).toBeNull();
    await write("Task B");
    await waitFor(() => expect(api.sendAgentChatMessage).toHaveBeenCalledTimes(2));
    expect(siblings.startSibling).not.toHaveBeenCalled();
    await act(async () => { accept({ turn_id: "t1" }); });
    await waitFor(() => expect(siblings.startSibling).toHaveBeenCalledTimes(1));
    expect(siblings.startSibling.mock.calls[0]).toMatchObject(["first", { text: "Task A" }]);
  });

  it.each([["accepted", true], ["refused", false]])("keeps what was picked meanwhile for the next thread when the first message is %s", async (_how, accepted) => {
    const other = { ...project, id: "p2", path: "/other", name: "Other" } as IdeProject;
    useIdeProjectsStore.setState({ projects: [project, other] });
    let settle = () => {};
    api.sendAgentChatMessage.mockImplementationOnce(() => new Promise((resolve, reject) => {
      settle = () => (accepted ? resolve({ turn_id: "t1" }) : reject(new Error("not signed in")));
    }));
    render(<ThreadView onScreen />);
    await pick("openai-codex", "GPT-6.2 Astra");
    await write("Task A");
    await waitFor(() => expect(api.sendAgentChatMessage).toHaveBeenCalledTimes(1));
    act(() => useIdeThreadsStore.getState().newThread("p2"));
    await pick("claude-api", "Sonnet 5.6");
    await act(async () => { settle(); });
    expect(screen.getAllByTestId("thread-also-model").map((chip) => chip.textContent)).toEqual([expect.stringContaining("Sonnet 5.6")]);
    expect(screen.getByTestId("thread-worktree-toggle").getAttribute("aria-pressed")).toBe("true");
    // They belong to that project's draft.
    act(() => useIdeThreadsStore.getState().newThread("p1"));
    await waitFor(() => expect(git.inspectGit).toHaveBeenLastCalledWith("/repo", expect.anything()));
    await screen.findByTestId("thread-also-add");
    // The refused message's own model is back only where nothing was picked since.
    expect(screen.queryByText("Sonnet 5.6")).toBeNull();
  });

  it("opens no column beside a team thread", async () => {
    let arrive = (_thread: AgentChatSession) => {};
    siblings.startSibling.mockImplementation(() => new Promise<AgentChatSession>((resolve) => { arrive = resolve; }));
    render(<ThreadView onScreen />);
    await pick("openai-codex", "GPT-6.2 Astra");
    await write("Fix the login");
    await waitFor(() => expect(siblings.startSibling).toHaveBeenCalled());
    act(() => useIdeThreadsStore.getState().openTeam("team-1", "p1"));
    await act(async () => { arrive(row("also-gpt")); });
    expect(useIdeThreadsStore.getState().split).toEqual([]);
  });

  it("starts the next new thread with one model, and Escape does not take the message back", async () => {
    render(<ThreadView onScreen />);
    await pick("openai-codex", "GPT-6.2 Astra");
    await write("Fix the login");
    await waitFor(() => expect(siblings.startSibling).toHaveBeenCalled());
    // The agent has the message and only thinks: a single thread would give it back now.
    act(() => {
      const { ingest } = useThreadChatStore.getState();
      ingest({ seq: 1, ts_ms: Date.now(), kind: "user_message", payload: { text: "Fix the login" } });
      ingest({ seq: 2, ts_ms: Date.now(), kind: "turn_started", payload: { turn_id: "t1", provider: "claude-api", model: "opus", runner: "claude-cli" } });
    });
    const cancel = vi.spyOn(useThreadChatStore.getState(), "cancel");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(cancel).not.toHaveBeenCalled();
    expect((screen.getByTestId("thread-composer-input") as HTMLTextAreaElement).value).toBe("");
    act(() => useIdeThreadsStore.getState().newThread("p1"));
    await screen.findByTestId("thread-also-add");
    expect(screen.queryByTestId("thread-also")).toBeNull();
  });

  it("names the model that did not start and lets the others work", async () => {
    siblings.startSibling.mockRejectedValueOnce(new Error("Codex is not signed in"));
    render(<ThreadView onScreen />);
    await pick("openai-codex", "GPT-6.2 Astra");
    await pick("claude-api", "Sonnet 5.6");
    await write("Fix the login");
    await waitFor(() => expect(toasts()).toContainEqual(["error", "GPT-6.2 Astra did not start: Codex is not signed in"]));
    await waitFor(() => expect(useIdeThreadsStore.getState().split.map((thread) => thread.sessionId)).toEqual(["also-sonnet"]));
  });

  it("keeps each thread on its own model when its column opens", async () => {
    siblings.startSibling.mockImplementation(async () => row("also-gpt", { provider: "openai-codex", model: "gpt" }));
    render(<ThreadColumns onScreen />);
    await pick("openai-codex", "GPT-6.2 Astra");
    await write("Fix the login");
    await screen.findByTestId("thread-column-also-gpt");
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });
    // The list does not hold the thread yet: its column must not take it for a new
    // one and switch it to the model picked last.
    expect(useThreadChatStore.getState().sessions.map((thread) => thread.session_id)).not.toContain("also-gpt");
    expect(api.patchAgentChatSession).not.toHaveBeenCalled();
  });

  it("files a thread without showing it once the person has moved on", async () => {
    let arrive = (_thread: AgentChatSession) => {};
    siblings.startSibling.mockImplementation(() => new Promise<AgentChatSession>((resolve) => { arrive = resolve; }));
    render(<ThreadView onScreen />);
    await pick("openai-codex", "GPT-6.2 Astra");
    await write("Fix the login");
    await waitFor(() => expect(siblings.startSibling).toHaveBeenCalled());
    act(() => useIdeThreadsStore.getState().openThread("another", "p1"));
    await act(async () => { arrive(row("also-gpt")); });
    expect(useIdeThreadsStore.getState().split).toEqual([]);
    expect(useIdeThreadsStore.getState().projectOf["also-gpt"]).toBe("p1");
  });

  it("stops at as many as fit side by side, and one can be taken away again", async () => {
    render(<ThreadView onScreen />);
    for (let index = 0; index < 3; index += 1) await pick("openai-codex", "GPT-6.2 Astra");
    expect(screen.queryByTestId("thread-also-add")).toBeNull();
    fireEvent.click(screen.getAllByRole("button", { name: "Remove GPT-6.2 Astra" })[0]);
    expect(screen.getAllByTestId("thread-also-model")).toHaveLength(2);
    expect(screen.getByTestId("thread-also-add")).toBeTruthy();
    act(() => useIdeThreadsStore.setState({ maxColumns: 3 }));
    expect(screen.queryByTestId("thread-also-add")).toBeNull();
  });

  it("is not offered outside a Git repository or on another computer", async () => {
    git.inspectGit.mockResolvedValue({ is_repo: false, branches: [], changes: [], remotes: [] });
    const { unmount } = render(<ThreadView onScreen />);
    await waitFor(() => expect(git.inspectGit).toHaveBeenCalled());
    await act(async () => { await Promise.resolve(); });
    expect(screen.queryByTestId("thread-also-add")).toBeNull();
    unmount();

    git.inspectGit.mockResolvedValue({ is_repo: true, branch: "main", default_branch: "main", branches: [], changes: [], remotes: [] });
    render(<ThreadView onScreen />);
    await screen.findByTestId("thread-also-add");
    await act(async () => { await useThreadChatStore.getState().setDraft({ computerId: "build-box" }); });
    expect(screen.queryByTestId("thread-also-add")).toBeNull();
  });
});
