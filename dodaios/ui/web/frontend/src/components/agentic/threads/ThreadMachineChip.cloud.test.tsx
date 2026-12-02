import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentChatProvider, AgentChatSession } from "@/lib/agentChatApi";
import type { CloudCapability } from "@/lib/agentCloudApi";
import type { IdeProject } from "@/lib/agenticIdeApi";
import { useEventStore } from "@/store/events";

const cloudApi = vi.hoisted(() => ({
  fetchCloudEnvironments: vi.fn(),
  fetchSessionCloudStatus: vi.fn(),
  fetchSessionCloudDiff: vi.fn(),
  applySessionCloudResult: vi.fn(),
}));
vi.mock("@/lib/agentCloudApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/agentCloudApi")>()),
  ...cloudApi,
}));

const computers = vi.hoisted(() => ({ rows: [] as unknown[] }));
vi.mock("@/hooks/useComputers", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useComputers")>()),
  useComputerChoiceList: () => ({ computers: computers.rows, loaded: true }),
}));

const git = vi.hoisted(() => ({ inspectGit: vi.fn(), prepareGit: vi.fn(), fetchLinkedRepos: vi.fn(), cloneGitHubRepo: vi.fn() }));
vi.mock("@/lib/gitApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/gitApi")>()),
  ...git,
}));

import { ThreadBranchBar } from "./ThreadBranchBar";
import { ThreadCloudBar } from "./ThreadCloudBar";
import { ThreadMachineChip } from "./ThreadMachineChip";

const AGY_CLOUD: CloudCapability = {
  label: "Antigravity Cloud",
  mode: "stream",
  requires_env: false,
  supports_env: true,
  portal_url: "",
  supports_apply: false,
  supports_diff: false,
};

const CLAUDE_CLOUD: CloudCapability = {
  label: "Claude Cloud",
  mode: "session",
  requires_env: false,
  supports_env: true,
  portal_url: "https://claude.ai/code",
  supports_apply: true,
  supports_diff: false,
};

const CODEX_CLOUD: CloudCapability = {
  label: "Codex Cloud",
  mode: "task",
  requires_env: true,
  supports_env: true,
  portal_url: "https://chatgpt.com/codex",
  supports_apply: true,
  supports_diff: true,
};

function provider(id: string, cloud: CloudCapability | null): Pick<AgentChatProvider, "id" | "cloud"> {
  return { id, cloud };
}

beforeEach(() => {
  localStorage.clear();
  computers.rows = [];
  cloudApi.fetchCloudEnvironments.mockReset().mockResolvedValue({
    capability: CODEX_CLOUD,
    environments: [{ id: "env_main", label: "dodaios/main", detail: "main" }],
    portal_url: "https://chatgpt.com/codex",
  });
  cloudApi.fetchSessionCloudStatus.mockReset();
  cloudApi.fetchSessionCloudDiff.mockReset();
  cloudApi.applySessionCloudResult.mockReset();
  git.inspectGit.mockReset().mockResolvedValue({
    is_repo: true, is_worktree: false, branch: "main", dirty: false, default_branch: "main",
    main_root: "C:\\repo", branches: [{ name: "main", current: true, upstream: "", committed_at: 0, worktree: "" }],
    changes: [], remotes: [],
  });
  git.fetchLinkedRepos.mockReset().mockResolvedValue({});
  useEventStore.setState({ toasts: [] });
});

afterEach(() => cleanup());

describe("ThreadMachineChip provider cloud selection", () => {
  it("hides the Cloud section when the chosen provider has no cloud capability", () => {
    render(
      <ThreadMachineChip computerId="" onChange={vi.fn()} draft locked={false} className=""
        provider={provider("opencode", null)} projectKey="p1" />,
    );
    fireEvent.click(screen.getByTestId("thread-machine"));
    expect(screen.queryByText("Cloud")).toBeNull();
    expect(screen.getByRole("menuitem", { name: /This computer/ })).toBeTruthy();
  });

  it("shows provider-specific cloud labels and selects cloud immediately for streaming/session runners", () => {
    const onChange = vi.fn();
    const { rerender } = render(
      <ThreadMachineChip computerId="" onChange={onChange} draft locked={false} className=""
        provider={provider("antigravity", AGY_CLOUD)} projectKey="p1" />,
    );
    fireEvent.click(screen.getByTestId("thread-machine"));
    fireEvent.click(screen.getByRole("menuitem", { name: /Antigravity Cloud/ }));
    expect(onChange).toHaveBeenCalledWith("cloud");

    rerender(
      <ThreadMachineChip computerId="cloud" onChange={onChange} draft locked={false} className=""
        provider={provider("claude-api", CLAUDE_CLOUD)} projectKey="p1" />,
    );
    expect(screen.getByTestId("thread-machine").textContent).toContain("Claude Cloud");
  });

  it("discovers and remembers Codex Cloud environment IDs per project", async () => {
    const onChange = vi.fn();
    render(
      <ThreadMachineChip computerId="" onChange={onChange} draft locked={false} className=""
        provider={provider("codex", CODEX_CLOUD)} projectKey="proj-a" folder="C:\\repo" />,
    );
    fireEvent.click(screen.getByTestId("thread-machine"));
    const suggestion = await screen.findByRole("button", { name: "dodaios/main" });
    fireEvent.click(suggestion);
    expect(onChange).toHaveBeenCalledWith("cloud:env_main");
    expect(localStorage.getItem("jarvis.agenticIde.cloudEnv.codex.proj-a")).toBe("env_main");
  });

  it("falls back to local when switching a cloud draft to a provider without cloud mode", () => {
    const onChange = vi.fn();
    render(
      <ThreadMachineChip computerId="cloud" onChange={onChange} draft locked={false} className=""
        provider={provider("opencode", null)} projectKey="p1" />,
    );
    expect(onChange).toHaveBeenCalledWith("");
  });

  it("hides the local worktree toggle in ThreadBranchBar when cloud is selected", async () => {
    const proj = { id: "p1", path: "C:\\repo", name: "Repo", color: null, pinned: false, archived: false, scratch: false, created_at: 0, last_opened_at: 0, exists: true, chats: 0, workspaces: [] } as IdeProject;
    render(
      <ThreadBranchBar folder={proj.path} project={proj} projects={[proj]} onProject={vi.fn()} onConnect={vi.fn()}
        computerId="cloud" onComputer={vi.fn()} provider={provider("claude-api", CLAUDE_CLOUD)}
        draft checkout="current" onCheckout={vi.fn()} base="" onBase={vi.fn()} locked={false} />,
    );
    await waitFor(() => expect(screen.getByTestId("thread-branch").textContent).toContain("main"));
    expect(screen.queryByTestId("thread-worktree-toggle")).toBeNull();
  });
});

describe("ThreadCloudBar", () => {
  const baseSession = {
    session_id: "s-cloud-1",
    title: "Cloud task",
    provider: "codex",
    model: "",
    effort: "",
    cwd: "C:\\repo",
    permission_mode: "",
    computer_id: "cloud:env_main",
    vendor_session: "task_123",
    created_ms: 0,
    updated_ms: 0,
    message_count: 2,
    preview: "",
  } as AgentChatSession;

  it("refreshes status, toggles diff preview and applies Codex Cloud changes locally", async () => {
    cloudApi.fetchSessionCloudStatus.mockResolvedValue({
      runner: "codex-cli", mode: "task", task_id: "task_123", status: "ready",
      url: "https://chatgpt.com/codex/tasks/task_123", summary: "Done", can_diff: true, can_apply: true,
    });
    cloudApi.fetchSessionCloudDiff.mockResolvedValue({ task_id: "task_123", diff: "+const ok = true;" });
    cloudApi.applySessionCloudResult.mockResolvedValue({
      ok: true, applied: true, task_id: "task_123", output: "Applied cleanly", command: "codex cloud apply task_123", url: "",
    });

    render(<ThreadCloudBar session={baseSession} cloud={CODEX_CLOUD} />);
    await act(async () => { fireEvent.click(screen.getByTestId("thread-cloud-refresh")); });
    expect(screen.getByText("ready")).toBeTruthy();

    await act(async () => { fireEvent.click(screen.getByTestId("thread-cloud-diff")); });
    expect(screen.getByTestId("thread-cloud-diff-body").textContent).toContain("+const ok = true;");

    await act(async () => { fireEvent.click(screen.getByTestId("thread-cloud-apply")); });
    expect(useEventStore.getState().toasts.at(-1)?.message).toContain("Applied cleanly");
  });

  it("renders Claude Cloud open link and teleport copy action", async () => {
    cloudApi.applySessionCloudResult.mockResolvedValue({
      ok: true, applied: false, task_id: "session_01ABC", output: "",
      command: "claude --teleport session_01ABC", url: "https://claude.ai/code/session_01ABC",
    });
    render(
      <ThreadCloudBar
        session={{ ...baseSession, provider: "claude-api", computer_id: "cloud", vendor_session: "session_01ABC" }}
        cloud={CLAUDE_CLOUD}
      />,
    );
    expect(screen.getByTestId("thread-cloud-open").getAttribute("href")).toBe("https://claude.ai/code/session_01ABC");
    await act(async () => { fireEvent.click(screen.getByTestId("thread-cloud-apply")); });
    expect(useEventStore.getState().toasts.at(-1)?.message).toContain("claude --teleport session_01ABC");
  });
});
