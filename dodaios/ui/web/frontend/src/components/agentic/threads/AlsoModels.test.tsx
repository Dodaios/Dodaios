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
    "openai-codex": { label: "Full access", more: true }, "claude-api": { label: "Ask first", more: false },
  });
  useEventStore.setState({ toasts: [] });
  useIdeProjectsStore.setState({ projects: [project], activeWorkspaceId: null, loaded: true });
  useIdeThreadsStore.setState({ layout: "threads", selection: { projectId: "p1", sessionId: null }, projectOf: {}, seen: {}, archived: {}, focusNonce: 0, split: [], mainAt: 0 });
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
    expect(access.className).toContain("text-warning");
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
