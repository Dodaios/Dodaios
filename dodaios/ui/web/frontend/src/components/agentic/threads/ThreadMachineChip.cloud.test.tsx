import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentChatProvider } from "@/lib/agentChatApi";
import type { CloudCapability } from "@/lib/agentCloudApi";
import type { IdeProject } from "@/lib/agenticIdeApi";

const computers = vi.hoisted(() => ({ rows: [] as unknown[] }));
vi.mock("@/hooks/useComputers", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useComputers")>()),
  useComputerChoiceList: () => ({ computers: computers.rows, loaded: true }),
}));

const git = vi.hoisted(() => ({
  inspectGit: vi.fn(),
  prepareGit: vi.fn(),
  fetchLinkedRepos: vi.fn(),
  cloneGitHubRepo: vi.fn(),
  fetchGitHubBranches: vi.fn(),
}));
vi.mock("@/lib/gitApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/gitApi")>()),
  ...git,
}));

const ghOverview = vi.hoisted(() => ({ fetchGitHubRepos: vi.fn() }));
vi.mock("@/components/agentic/sidePanel/git/gitOverviewApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/agentic/sidePanel/git/gitOverviewApi")>()),
  ...ghOverview,
}));

import { ThreadBranchBar } from "./ThreadBranchBar";
import { ThreadMachineChip } from "./ThreadMachineChip";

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

