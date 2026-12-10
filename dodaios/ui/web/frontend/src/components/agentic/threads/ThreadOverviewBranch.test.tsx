import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { BranchRow, RepoOverview } from "../sidePanel/git/gitOverviewApi";
import {
  branchVisualStatus,
  resetThreadOverviewBranchCache,
  sortLocalBranches,
  ThreadOverviewBranch,
} from "./ThreadOverviewBranch";

const mocks = vi.hoisted(() => ({
  fetchGitOverview: vi.fn(),
  switchBranch: vi.fn(),
}));

vi.mock("../sidePanel/git/gitOverviewApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../sidePanel/git/gitOverviewApi")>()),
  fetchGitOverview: mocks.fetchGitOverview,
}));

vi.mock("@/lib/gitApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/gitApi")>()),
  switchBranch: mocks.switchBranch,
}));

function branch(name: string, overrides: Partial<BranchRow> = {}): BranchRow {
  return {
    name,
    current: false,
    remote_only: false,
    upstream: "",
    ahead: 0,
    behind: 0,
    head: "abc1234",
    committed_at: 1000,
    worktree: "",
    on_github: false,
    merged_into: [],
    pull_requests: [],
    ci: { state: "none", url: "", total: 0, passed: 0, failed: 0, running: 0, pending: 0, commit: "", names: [] },
    ci_stale: false,
    base_ahead: null,
    base_behind: null,
    ...overrides,
  };
}

function repoOverview(branches: BranchRow[], currentBranch = "main"): RepoOverview {
  return {
    available: true,
    reason: "",
    root: "/repo",
    branch: currentBranch,
    detached: false,
    head: "abc1234",
    default_branch: "main",
    branches,
    remote_branches: [],
    truncated: false,
    github: { available: false, reason: "", code: "", repo: "", suggested_repo: "", source: "", repo_url: "", fetched_at: 0 },
  };
}

beforeEach(() => {
  resetThreadOverviewBranchCache();
  mocks.fetchGitOverview.mockReset();
  mocks.switchBranch.mockReset().mockResolvedValue({ branch: "feat/open", message: "Switched" });
});

afterEach(() => cleanup());

describe("branchVisualStatus", () => {
  it("classifies default, locally merged, PR-merged, unmerged, draft and closed branches", () => {
    expect(branchVisualStatus(branch("main", { current: true }), "main").kind).toBe("default");

    const localMerged = branchVisualStatus(
      branch("fix/local", { merged_into: [{ target: "main", via: "git", number: null, url: "" }] }),
      "main",
    );
    expect(localMerged.kind).toBe("merged");
    expect(localMerged.source).toBe("local");
    expect(localMerged.tone).toBe("text-muted-foreground");
    expect(localMerged.mergedTarget).toBe("main");

    const prMerged = branchVisualStatus(
      branch("fix/pr", { merged_into: [{ target: "main", via: "pull_request", number: 42, url: "" }] }),
      "main",
    );
    expect(prMerged.kind).toBe("merged");
    expect(prMerged.source).toBe("github");
    expect(prMerged.tone).not.toBe("text-muted-foreground");

    const unmerged = branchVisualStatus(branch("feat/wip", { base_ahead: 3 }), "main");
    expect(unmerged.kind).toBe("unmerged");
    expect(unmerged.source).toBe("local");
    expect(unmerged.tone).toBe("text-muted-foreground");
    expect(unmerged.aheadOfBase).toBe(3);

    const openPr = branchVisualStatus(
      branch("feat/open-pr", {
        pull_requests: [{
          number: 11, title: "Open PR", url: "", state: "open", base: "main", head: "feat/open-pr",
          head_oid: "", merged_at: "", updated_at: "", queue_position: null,
          ci: { state: "none", url: "", total: 0, passed: 0, failed: 0, running: 0, pending: 0, commit: "", names: [] },
        }],
      }),
      "main",
    );
    expect(openPr.kind).toBe("open");
    expect(openPr.source).toBe("github");
    expect(openPr.tone).not.toBe("text-muted-foreground");

    const draft = branchVisualStatus(
      branch("feat/draft", {
        pull_requests: [{
          number: 12, title: "WIP", url: "", state: "draft", base: "main", head: "feat/draft",
          head_oid: "", merged_at: "", updated_at: "", queue_position: null,
          ci: { state: "none", url: "", total: 0, passed: 0, failed: 0, running: 0, pending: 0, commit: "", names: [] },
        }],
      }),
      "main",
    );
    expect(draft.kind).toBe("draft");

    const closed = branchVisualStatus(
      branch("feat/closed", {
        pull_requests: [{
          number: 13, title: "Old", url: "", state: "closed", base: "main", head: "feat/closed",
          head_oid: "", merged_at: "", updated_at: "", queue_position: null,
          ci: { state: "none", url: "", total: 0, passed: 0, failed: 0, running: 0, pending: 0, commit: "", names: [] },
        }],
      }),
      "main",
    );
    expect(closed.kind).toBe("closed");
  });

  it("filters out remote-only branches and orders current, default, then newest commit", () => {
    const sorted = sortLocalBranches(
      [
        branch("origin/remote-only", { remote_only: true, committed_at: 9999 }),
        branch("feat/older", { committed_at: 100 }),
        branch("main", { committed_at: 50 }),
        branch("feat/current", { current: true, committed_at: 10 }),
        branch("feat/newer", { committed_at: 500 }),
      ],
      "main",
    );
    expect(sorted.map((item) => item.name)).toEqual(["feat/current", "main", "feat/newer", "feat/older"]);
  });
});

describe("ThreadOverviewBranch", () => {
  it("shows merged status for a locally merged current branch and lists local branches in the dropdown", async () => {
    const overview = repoOverview(
      [
        branch("main", { committed_at: 100 }),
        branch("fix/merged", {
          current: true,
          committed_at: 300,
          merged_into: [{ target: "main", via: "git", number: null, url: "" }],
        }),
        branch("feat/open", { committed_at: 200, base_ahead: 2 }),
        branch("feat/in-wt", { committed_at: 150, worktree: "/repo-wt" }),
      ],
      "fix/merged",
    );
    mocks.fetchGitOverview.mockResolvedValue(overview);
    const onOpenGitTab = vi.fn();
    const onBranchSwitched = vi.fn();

    render(
      <ThreadOverviewBranch
        folder="/repo"
        workspaceId={null}
        fallbackBranch="fix/merged"
        githubStatus={null}
        stamp={1}
        running={false}
        onScreen
        onOpenGitTab={onOpenGitTab}
        onBranchSwitched={onBranchSwitched}
      />,
    );

    await waitFor(() => expect(screen.getByTestId("thread-overview-git").getAttribute("data-branch-status")).toBe("merged"));
    expect(screen.getByTestId("thread-overview-branch").textContent).toBe("fix/merged");
    expect(screen.getByTestId("thread-overview-branch-status").textContent).toBe("Merged");

    fireEvent.click(screen.getByTestId("thread-overview-git"));
    const items = screen.getAllByTestId("thread-overview-branch-item");
    expect(items.map((el) => [el.getAttribute("data-branch"), el.getAttribute("data-status")])).toEqual([
      ["fix/merged", "merged"],
      ["main", "default"],
      ["feat/open", "unmerged"],
      ["feat/in-wt", "unmerged"],
    ]);

    // Branch open in another worktree is disabled for checkout here.
    expect((items[3] as HTMLButtonElement).disabled).toBe(true);

    // Clicking an available local branch switches to it.
    fireEvent.click(items[2]);
    await waitFor(() => expect(mocks.switchBranch).toHaveBeenCalledTimes(1));
    expect(mocks.switchBranch.mock.calls[0][1]).toBe("feat/open");
    expect(onBranchSwitched).toHaveBeenCalledTimes(1);
  });
});
