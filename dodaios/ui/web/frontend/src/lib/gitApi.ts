/**
 * Client for `/api/agentic-ide/git` — the Agentic IDE's Git panel and the
 * git options offered when a workspace or an agent is opened.
 *
 * Every call names the folder it works on (a workspace folder, a project path
 * or a worktree). A failed git call rejects with a {@link GitApiError} whose
 * `code` tells the UI which follow-up it can offer (`dirty` → "remove anyway?").
 */
import { fill, translate } from "@/i18n";

export type GitPrepareMode =
  | "current"
  | "init"
  | "new_branch"
  | "switch_branch"
  | "new_worktree"
  | "open_worktree";

export interface GitChange {
  path: string;
  /** Git's own letters: M modified, A added, D deleted, R renamed, ? untracked, U conflicted, . unchanged; ! is one Git cannot check. */
  index: string;
  worktree: string;
}

export interface GitBranch {
  name: string;
  current: boolean;
  upstream: string;
  committed_at: number;
  /** The checkout this branch is open in, if any. */
  worktree: string;
}

export interface GitWorktree {
  path: string;
  branch: string;
  head: string;
  main: boolean;
  detached: boolean;
  locked: boolean;
  prunable: boolean;
  current: boolean;
}

export interface GitRepoInfo {
  folder: string;
  git_available: boolean;
  gh_available: boolean;
  is_repo: boolean;
  local_only?: boolean;
  root: string;
  main_root: string;
  is_worktree: boolean;
  branch: string;
  detached: boolean;
  unborn: boolean;
  head: string;
  upstream: string;
  ahead: number;
  behind: number;
  staged: number;
  unstaged: number;
  untracked: number;
  conflicted: number;
  insertions: number;
  deletions: number;
  dirty: boolean;
  default_branch: string;
  remotes: string[];
  branches: GitBranch[];
  remote_branches: string[];
  worktrees: GitWorktree[];
  changes: GitChange[];
  suggested_branch: string;
  worktree_dir: string;
  github_repo?: string;
}

/** What a workspace or agent should do with git before it starts. */
export interface GitPlan {
  mode: GitPrepareMode;
  branch: string;
  /** Base branch/commit for a new branch or worktree; the worktree path for `open_worktree`. */
  base: string;
}

export interface GitPrepared {
  folder: string;
  branch: string;
  created: boolean;
  message: string;
}

export class GitApiError extends Error {
  constructor(message: string, readonly code: string) {
    super(message);
    this.name = "GitApiError";
  }
}

const BASE = "/api/agentic-ide/git";

async function failure(res: Response): Promise<GitApiError> {
  // A backend that predates these routes: new code ships as a frontend bundle
  // that reloads on its own, while Python routes load at the next app start.
  if (res.status === 404) return new GitApiError(translate("shell_errors.git_after_restart"), "unavailable");
  try {
    const body = (await res.json()) as { detail?: unknown };
    const detail = body.detail;
    if (detail && typeof detail === "object" && "message" in detail) {
      const { message, code } = detail as { message: string; code?: string };
      return new GitApiError(message, code ?? "failed");
    }
    if (typeof detail === "string") return new GitApiError(detail, "failed");
  } catch {
    // Not JSON (a proxy error page): the status line is all there is to say.
  }
  return new GitApiError(fill(translate("shell_errors.git_request_failed"), { status: res.status }), "failed");
}

async function post<T>(path: string, body: object): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw await failure(res);
  return (await res.json()) as T;
}

export async function inspectGit(folder: string, signal?: AbortSignal): Promise<GitRepoInfo> {
  const res = await fetch(`${BASE}/inspect?folder=${encodeURIComponent(folder)}`, { signal });
  if (!res.ok) throw await failure(res);
  return (await res.json()) as GitRepoInfo;
}

export function prepareGit(folder: string, plan: GitPlan): Promise<GitPrepared> {
  return post<GitPrepared>("/prepare", { folder, mode: plan.mode, branch: plan.branch, base: plan.base });
}

export function commitAll(folder: string, message: string): Promise<{ commit: string }> {
  return post("/commit", { folder, message });
}

export function pushBranch(folder: string): Promise<{ upstream: string }> {
  return post("/push", { folder });
}

// The Git tab's actions name the open workspace, never a path: the backend
// takes the folder from the workspace, so they cannot act anywhere else.

/** Push the workspace's current branch, or `branch` without checking it out. */
export function pushWorkspaceBranch(workspaceId: string, branch = ""): Promise<{ upstream: string }> {
  return post("/branch/push", { workspace_id: workspaceId, branch });
}

/** Fast-forward the current branch; `rebase` replays local commits onto the remote ones. */
export function pullBranch(workspaceId: string, rebase = false): Promise<{ message: string }> {
  return post("/pull", { workspace_id: workspaceId, rebase });
}

export function switchBranch(workspaceId: string, branch: string): Promise<{ branch: string; message: string }> {
  return post("/switch", { workspace_id: workspaceId, branch });
}

/** Fast-forward `branch` to its upstream without switching to it. */
export function updateBranch(workspaceId: string, branch: string): Promise<{ message: string }> {
  return post("/branch/update", { workspace_id: workspaceId, branch });
}

/** Delete a local branch; rejects with code `unmerged` until `force` when its commits exist nowhere else. */
export function deleteBranch(
  workspaceId: string,
  branch: string,
  options: { force?: boolean; remote?: boolean; withWorktree?: boolean } = {},
): Promise<{ message: string }> {
  return post("/branch/delete", {
    workspace_id: workspaceId, branch, force: options.force ?? false, remote: options.remote ?? false, with_worktree: options.withWorktree ?? false,
  });
}

/** Open a pull request for the workspace's current branch, or for `branch`. */
export function openBranchPullRequest(
  workspaceId: string,
  options: { title?: string; body?: string; draft?: boolean; branch?: string } = {},
): Promise<{ url: string }> {
  return post("/branch/pull-request", {
    workspace_id: workspaceId,
    branch: options.branch ?? "",
    title: options.title ?? "",
    body: options.body ?? "",
    draft: options.draft ?? false,
  });
}

export function fetchRemotes(folder: string): Promise<{ ok: boolean }> {
  return post("/fetch", { folder });
}

export interface GeneratedPullRequestCopy {
  ok: boolean;
  title: string;
  body: string;
  used_ai: boolean;
}

export function generatePullRequestCopy(
  folder: string,
  branch = "",
  base = "",
): Promise<GeneratedPullRequestCopy> {
  return post<GeneratedPullRequestCopy>("/pull-request/generate", { folder, branch, base });
}

export function openPullRequest(
  folder: string,
  options: { title?: string; body?: string; draft?: boolean } = {},
): Promise<{ url: string }> {
  return post("/pull-request", {
    folder,
    title: options.title ?? "",
    body: options.body ?? "",
    draft: options.draft ?? false,
  });
}

export function mergeBack(folder: string, into = ""): Promise<{ commit: string }> {
  return post("/merge", { folder, into });
}

export function removeWorktree(
  folder: string,
  worktree: string,
  options: { force?: boolean; deleteBranch?: boolean } = {},
): Promise<{ message: string }> {
  return post("/worktrees/remove", {
    folder, worktree, force: options.force ?? false, delete_branch: options.deleteBranch ?? false,
  });
}

export function pruneWorktrees(folder: string): Promise<{ ok: boolean }> {
  return post("/worktrees/prune", { folder });
}

/** `project id → owner/name` for the connected folders that are a GitHub repository. */
export async function fetchLinkedRepos(signal?: AbortSignal): Promise<Record<string, string>> {
  const res = await fetch(`${BASE}/github/linked`, { signal });
  if (!res.ok) throw await failure(res);
  return ((await res.json()) as { linked?: Record<string, string> }).linked ?? {};
}

/**
 * `owner/name` (lower case) → folder, for the GitHub repositories that are a
 * connected folder already.
 *
 * Null from a backend that predates the field. Such a backend also predates
 * the clone route's safeguards (it clones into `~/Dodaios` even when that is
 * a source checkout, and does not look at connected folders first), so a
 * picker offers no GitHub against it. A checkout that follows main runs the
 * new bundle against the old backend until the app restarts.
 */
export async function fetchLinkedFolders(signal?: AbortSignal): Promise<Record<string, string> | null> {
  const res = await fetch(`${BASE}/github/linked`, { signal });
  if (!res.ok) throw await failure(res);
  return ((await res.json()) as { folders?: Record<string, string> }).folders ?? null;
}

export interface GitHubClone {
  folder: string;
  repo: string;
  /** False when the repository was already on this computer. */
  created: boolean;
}

/** Bring `owner/name` onto this computer (or find the clone made earlier). Can take minutes. */
export function cloneGitHubRepo(repo: string): Promise<GitHubClone> {
  return post<GitHubClone>("/github/clone", { repo });
}

export function startProject(source: "new" | "url", value: string): Promise<{ folder: string }> {
  return post("/projects", { source, value });
}

export interface PlaygroundProject {
  folder: string;
  name: string;
  starter_prompt: string;
}

/** Create or open the offline Dodaios Playground repository. */
export function openPlayground(reset = false): Promise<PlaygroundProject> {
  return post<PlaygroundProject>("/playground", { reset });
}

export interface GitHubBranches {
  connected: boolean;
  repo: string;
  default_branch: string;
  branches: string[];
  reason?: string;
}

/** Remote branches of `owner/name` on GitHub without requiring a local clone. */
export async function fetchGitHubBranches(
  repo: string,
  signal?: AbortSignal,
): Promise<GitHubBranches> {
  const res = await fetch(`${BASE}/github/branches?repo=${encodeURIComponent(repo)}`, { signal });
  if (!res.ok) throw await failure(res);
  return (await res.json()) as GitHubBranches;
}

/** The plan that changes nothing: run in the folder as it is. */
export const KEEP_CHECKOUT: GitPlan = { mode: "current", branch: "", base: "" };

/** The last path segment, for labels ("…/.worktrees/agent-x" → "agent-x"). */
export function folderName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).at(-1) ?? path;
}
