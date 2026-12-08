import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentChatProvider, AgentChatSession } from "@/lib/agentChatApi";
import type { CloudCapability } from "@/lib/agentCloudApi";
import type { IdeProject } from "@/lib/agenticIdeApi";

const cloudApi = {
  fetchSessionCloudStatus: vi.fn(),
  fetchSessionCloudDiff: vi.fn(),
  applySessionCloudResult: vi.fn(),
  syncSessionCloud: vi.fn(),
};
const computers = { rows: [] as unknown[] };
const git = {
  inspectGit: vi.fn(),
  prepareGit: vi.fn(),
  fetchLinkedRepos: vi.fn(),
  cloneGitHubRepo: vi.fn(),
  fetchGitHubBranches: vi.fn(),
};
const ghOverview = { fetchGitHubRepos: vi.fn() };

let useEventStore: typeof import("@/store/events").useEventStore;
let ThreadBranchBar: typeof import("./ThreadBranchBar").ThreadBranchBar;
let ThreadCloudBar: typeof import("./ThreadCloudBar").ThreadCloudBar;
let ThreadMachineChip: typeof import("./ThreadMachineChip").ThreadMachineChip;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/lib/agentCloudApi", async (importOriginal) => ({
    ...(await importOriginal<typeof import("@/lib/agentCloudApi")>()),
    ...cloudApi,
  }));
  vi.doMock("@/hooks/useComputers", async (importOriginal) => ({
    ...(await importOriginal<typeof import("@/hooks/useComputers")>()),
    useComputerChoiceList: () => ({ computers: computers.rows, loaded: true }),
  }));
  vi.doMock("@/lib/gitApi", async (importOriginal) => ({
    ...(await importOriginal<typeof import("@/lib/gitApi")>()),
    ...git,
  }));
  vi.doMock("@/components/agentic/sidePanel/git/gitOverviewApi", async (importOriginal) => ({
    ...(await importOriginal<typeof import("@/components/agentic/sidePanel/git/gitOverviewApi")>()),
    ...ghOverview,
  }));

  ({ useEventStore } = await import("@/store/events"));
  ({ ThreadBranchBar } = await import("./ThreadBranchBar"));
  ({ ThreadCloudBar } = await import("./ThreadCloudBar"));
  ({ ThreadMachineChip } = await import("./ThreadMachineChip"));
});

afterAll(() => {
  vi.doUnmock("@/lib/agentCloudApi");
  vi.doUnmock("@/hooks/useComputers");
  vi.doUnmock("@/lib/gitApi");
  vi.doUnmock("@/components/agentic/sidePanel/git/gitOverviewApi");
  vi.resetModules();
});

const CLAUDE_CLOUD: CloudCapability = {
  label: "Claude Cloud",
  mode: "session",
  requires_env: false,
  supports_env: false,
  portal_url: "https://claude.ai/code",
  supports_apply: true,
  supports_diff: false,
};

const CODEX_CLOUD: CloudCapability = {
  label: "Codex Cloud",
  mode: "task",
  requires_env: false,
  supports_env: false,
  portal_url: "https://chatgpt.com/codex",
  supports_apply: true,
  supports_diff: true,
};

const DEVIN_CLOUD: CloudCapability = {
  label: "Devin Cloud",
  mode: "session",
  requires_env: false,
  supports_env: false,
  portal_url: "https://app.devin.ai",
  supports_apply: false,
  supports_diff: false,
};

function provider(id: string, cloud: CloudCapability | null): Pick<AgentChatProvider, "id" | "cloud"> {
  return { id, cloud };
}

beforeEach(() => {
  localStorage.clear();
  computers.rows = [];
  cloudApi.fetchSessionCloudStatus.mockReset().mockResolvedValue({
    runner: "codex-cli", mode: "task", task_id: "task_123", status: "ready",
    url: "https://chatgpt.com/codex/tasks/task_123", summary: "Done", can_diff: true, can_apply: true,
  });
  cloudApi.fetchSessionCloudDiff.mockReset();
  cloudApi.applySessionCloudResult.mockReset();
  git.inspectGit.mockReset().mockResolvedValue({
    is_repo: true, is_worktree: false, branch: "main", dirty: true, default_branch: "main",
    main_root: "C:\\repo", github_repo: "Dodaios/Dodaios",
    branches: [{ name: "main", current: true, upstream: "", committed_at: 0, worktree: "" }],
    remote_branches: ["origin/main", "origin/dev"],
    changes: [], remotes: ["origin"],
  });
  git.prepareGit.mockReset();
  git.cloneGitHubRepo.mockReset();
  git.fetchLinkedRepos.mockReset().mockResolvedValue({ p1: "Dodaios/Dodaios" });
  git.fetchGitHubBranches.mockReset().mockResolvedValue({
    connected: true, repo: "Dodaios/Dodaios", default_branch: "main", branches: ["main", "dev"],
  });
  ghOverview.fetchGitHubRepos.mockReset().mockResolvedValue({
    connected: true,
    source: "github",
    login: "ruben",
    repos: [
      { name: "Dodaios/Dodaios", description: "", private: false, fork: false, url: "", pushed_at: "" },
      { name: "Dodaios/ste80-humanizer", description: "", private: true, fork: false, url: "", pushed_at: "" },
    ],
    reason: "",
  });
  useEventStore.setState({ toasts: [] });
});

afterEach(() => cleanup());

describe("ThreadMachineChip provider cloud selection", () => {
  it("hides the Cloud section when the chosen provider has no cloud capability", () => {
    render(
      <ThreadMachineChip computerId="" onChange={vi.fn()} draft locked={false} className=""
        provider={provider("opencode", null)} />,
    );
    fireEvent.click(screen.getByTestId("thread-machine"));
    expect(screen.queryByText("Cloud")).toBeNull();
    expect(screen.getByRole("menuitem", { name: /This computer/ })).toBeTruthy();
  });

  it("shows only the clean cloud provider item without any Cloud environment ID box", () => {
    const onChange = vi.fn();
    const { rerender } = render(
      <ThreadMachineChip computerId="" onChange={onChange} draft locked={false} className=""
        provider={provider("codex", CODEX_CLOUD)} />,
    );
    fireEvent.click(screen.getByTestId("thread-machine"));
    expect(screen.queryByTestId("thread-cloud-env-panel")).toBeNull();
    expect(screen.queryByTestId("thread-cloud-env-input")).toBeNull();
    fireEvent.click(screen.getByRole("menuitem", { name: /Codex Cloud/ }));
    expect(onChange).toHaveBeenCalledWith("cloud");

    rerender(
      <ThreadMachineChip computerId="cloud" onChange={onChange} draft locked={false} className=""
        provider={provider("devin", DEVIN_CLOUD)} />,
    );
    expect(screen.getByTestId("thread-machine").textContent).toContain("Devin Cloud");
  });

  it("falls back to local when switching any thread (draft or existing) to a non-cloud provider", () => {
    const onChange = vi.fn();
    render(
      <ThreadMachineChip computerId="cloud" onChange={onChange} draft={false} locked={false} className=""
        provider={provider("opencode", null)} />,
    );
    expect(onChange).toHaveBeenCalledWith("");
  });
});

describe("ThreadBranchBar cloud GitHub repository and branch selection", () => {
  const proj = {
    id: "p1", path: "C:\\repo", name: "Dodaios", color: null, pinned: false,
    archived: false, scratch: false, created_at: 0, last_opened_at: 0, exists: true, chats: 0, workspaces: [],
  } as IdeProject;

  it("auto-selects the project's GitHub repo in Cloud mode and picks repos/branches without touching local git", async () => {
    const onCloudRepo = vi.fn();
    const onCloudBranch = vi.fn();
    render(
      <ThreadBranchBar
        folder={proj.path}
        project={proj}
        projects={[proj]}
        onProject={vi.fn()}
        onConnect={vi.fn()}
        computerId="cloud"
        onComputer={vi.fn()}
        provider={provider("codex", CODEX_CLOUD)}
        cloudRepo=""
        onCloudRepo={onCloudRepo}
        cloudBranch=""
        onCloudBranch={onCloudBranch}
        draft
        checkout="current"
        onCheckout={vi.fn()}
        base=""
        onBase={vi.fn()}
        locked={false}
      />,
    );

    // Chip automatically displays the linked GitHub repo instead of the local folder name.
    await waitFor(() => expect(screen.getByTestId("thread-folder").textContent).toContain("Dodaios/Dodaios"));
    expect(screen.queryByTestId("thread-worktree-toggle")).toBeNull();

    // Opening the repo dropdown shows GitHub repos (no Folders section, no local cloning).
    fireEvent.click(screen.getByTestId("thread-folder"));
    const otherRepo = await screen.findByRole("menuitem", { name: /Dodaios\/ste80-humanizer/ });
    expect(screen.queryByText("Folders")).toBeNull();
    fireEvent.click(otherRepo);
    expect(onCloudRepo).toHaveBeenCalledWith("Dodaios/ste80-humanizer");
    expect(git.cloneGitHubRepo).not.toHaveBeenCalled();

    // Picking a branch in Cloud mode calls onCloudBranch and NEVER runs prepareGit locally.
    await waitFor(() => expect(screen.getByTestId("thread-branch").textContent).toContain("main"));
    fireEvent.click(screen.getByTestId("thread-branch"));
    const devBranch = await screen.findByRole("menuitem", { name: /dev/ });
    fireEvent.click(devBranch);
    expect(onCloudBranch).toHaveBeenCalledWith("dev");
    expect(git.prepareGit).not.toHaveBeenCalled();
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
    computer_id: "cloud",
    vendor_session: "task_123",
    created_ms: 0,
    updated_ms: 0,
    message_count: 2,
    preview: "",
  } as AgentChatSession;

  it("auto-fetches status, toggles diff preview and applies Codex Cloud changes locally", async () => {
    cloudApi.fetchSessionCloudDiff.mockResolvedValue({ task_id: "task_123", diff: "+const ok = true;" });
    cloudApi.applySessionCloudResult.mockResolvedValue({
      ok: true, applied: true, task_id: "task_123", output: "Applied cleanly", command: "codex cloud apply task_123", url: "",
    });

    render(<ThreadCloudBar session={baseSession} cloud={CODEX_CLOUD} />);
    await waitFor(() => expect(screen.getByText("ready")).toBeTruthy());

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

  it("refreshes the same task after a follow-up and hides the previous result while it runs", async () => {
    const bar = (running: boolean) => <ThreadCloudBar session={baseSession} cloud={CODEX_CLOUD} running={running} />;
    const view = render(bar(false));
    await screen.findByText("ready");
    view.rerender(bar(true));
    expect(screen.queryByText("ready")).toBeNull();
    expect((screen.getByTestId("thread-cloud-apply") as HTMLButtonElement).disabled).toBe(true);

    cloudApi.fetchSessionCloudStatus.mockResolvedValue({
      task_id: "task_123", status: "failed", can_diff: false, can_apply: false,
    });
    view.rerender(bar(false));
    await screen.findByText("failed");
    expect(cloudApi.fetchSessionCloudStatus).toHaveBeenCalledTimes(2);
    expect(screen.getByText("task_123")).toBeTruthy();
  });

  it("shows live running state and triggers sync on Refresh for live-reattach Claude Cloud threads", async () => {
    const claudeLive: CloudCapability = { ...CLAUDE_CLOUD, supports_live_reattach: true };
    cloudApi.syncSessionCloud.mockReset().mockResolvedValue({ ok: true, syncing: true, running: true });
    cloudApi.fetchSessionCloudStatus.mockResolvedValue({
      runner: "claude-cli", mode: "session", task_id: "session_01LIVE", status: "idle",
      url: "https://claude.ai/code/session_01LIVE", summary: "", can_diff: false, can_apply: true,
    });
    const claudeSession = {
      ...baseSession,
      provider: "claude-api",
      computer_id: "cloud",
      vendor_session: "session_01LIVE",
    };
    const { rerender } = render(<ThreadCloudBar session={claudeSession} cloud={claudeLive} running />);
    expect(screen.getByText(/running/i)).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getByTestId("thread-cloud-refresh")); });
    expect(cloudApi.syncSessionCloud).toHaveBeenCalledWith("s-cloud-1");

    rerender(<ThreadCloudBar session={claudeSession} cloud={claudeLive} running={false} />);
    await screen.findByText("idle");
  });
});

