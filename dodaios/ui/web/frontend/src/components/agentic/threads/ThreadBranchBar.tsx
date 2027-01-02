import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useThreadActionsHost } from "@/store/threadActionsHost";
import { ThreadActions } from "./ThreadActions";
import { Check, ChevronDown, FolderGit2, GitBranch, Loader2 } from "lucide-react";
import type { ContextReading } from "@/components/agentchat/reduce";
import type { AgentChatProvider } from "@/lib/agentChatApi";
import { isCloudTarget } from "@/lib/agentCloudApi";
import type { IdeProject } from "@/lib/agenticIdeApi";
import { fetchGitHubBranches, inspectGit, prepareGit, type GitHubBranches, type GitRepoInfo } from "@/lib/gitApi";
import { cn } from "@/lib/utils";
import { useEventStore } from "@/store/events";
import { fill, useT } from "@/i18n";
import { ThreadContextRing } from "./ThreadContextRing";
import { ThreadFolderChip } from "./ThreadFolderChip";
import { RemoteCopy } from "../RemoteCopy";
import { ThreadMachineChip } from "./ThreadMachineChip";
import { ThreadPlanUsage } from "./ThreadPlanUsage";
import { ThreadMenuHeading, ThreadMenuItem, ThreadMenuSearch, ThreadPopover } from "./ThreadPopover";

/** Where a new thread's agent works: the project's own checkout, or a worktree of its own. */
export type ThreadCheckout = "current" | "worktree";

const BUTTON = "flex h-6 min-w-0 items-center gap-1.5 rounded-md px-1.5 text-xs text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50";

/** The repository state behind a folder, refreshed when the folder changes and on demand. */
export function useGitInfo(folder: string): { info: GitRepoInfo | null; loading: boolean; refresh: () => void } {
  // Instance-scoped SWR cache keeps the branch chip painted on frame 1 when
  // switching between threads across folders/worktrees without leaking state across mounts.
  const cacheRef = useRef<Map<string, GitRepoInfo>>(new Map());
  const [reading, setReading] = useState<{ folder: string; info: GitRepoInfo | null }>({ folder: "", info: null });
  const [loading, setLoading] = useState(false);
  const [nonce, setNonce] = useState(0);
  useEffect(() => {
    if (!folder) { setReading({ folder: "", info: null }); return; }
    const controller = new AbortController();
    setLoading(true);
    inspectGit(folder, controller.signal)
      .then((next) => {
        if (controller.signal.aborted) return;
        cacheRef.current.set(folder, next);
        setReading({ folder, info: next });
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        cacheRef.current.delete(folder);
        setReading({ folder, info: null });
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [folder, nonce]);
  const refresh = useCallback(() => setNonce((value) => value + 1), []);
  const info = !folder ? null : reading.folder === folder ? reading.info : (cacheRef.current.get(folder) ?? null);
  return { info, loading, refresh };
}

function sameRepo(a: string, b: string): boolean {
  return a.trim().toLowerCase() === b.trim().toLowerCase();
}

/**
 * The strip under the composer: where the thread works, read left to right —
 * the machine, the folder (or GitHub repo in cloud mode), the branch. A new
 * thread chooses all three, and whether it gets a worktree of its own (local
 * mode). At the right end: how much of the plan the thread's agent runs on is
 * spent, and how full its context window is.
 */
export function ThreadBranchBar({
  caption = false,
  fixedFolder = false,
  remoteSessionId = "",
  folder,
  project,
  projects,
  onProject,
  onConnect,
  computerId,
  onComputer,
  draft,
  checkout,
  onCheckout,
  worktreeOnly = false,
  onRepo,
  base,
  onBase,
  locked,
  provider = null,
  platform = "",
  contextSessionId = "",
  context,
  contextBreakdownSupported = true,
  cloudRepo = "",
  onCloudRepo,
  cloudBranch = "",
  onCloudBranch,
  pendingMove = "",
}: {
  caption?: boolean;
  fixedFolder?: boolean;
  remoteSessionId?: string;
  /** The thread's folder — the project's for a new thread. */
  folder: string;
  project: IdeProject | null;
  /** The connected folders a new thread can move to. */
  projects: IdeProject[];
  onProject: (projectId: string) => void;
  onConnect: () => void;
  /** The machine the turns run on; "" = this computer. */
  computerId: string;
  onComputer: (computerId: string) => void;
  draft: boolean;
  checkout: ThreadCheckout;
  onCheckout: (next: ThreadCheckout) => void;
  /** Several models are picked: each works in a worktree, so it cannot be switched off. */
  worktreeOnly?: boolean;
  /** Whether the folder is a Git repository, told whenever that is read. */
  onRepo?: (repo: boolean) => void;
  /** The branch a new worktree starts from; "" = the current branch. */
  base: string;
  onBase: (branch: string) => void;
  /** The agent is working: switching its branch now would pull files from under it. */
  locked: boolean;
  /** Active provider row (supplies runner-gated `cloud` capability for ThreadMachineChip). */
  provider?: Pick<AgentChatProvider, "id" | "cloud"> | null;
  /** The Agentic IDE key of the thread's CLI, whose plan usage the bar shows; "" = none. */
  platform?: string;
  /** The thread whose context window the ring shows; "" = no ring (a draft, a CLI that names no window). */
  contextSessionId?: string;
  /** The newest context reading of the thread's events. */
  context?: ContextReading;
  /** Whether the runner supports headless per-category context breakdown. */
  contextBreakdownSupported?: boolean;
  /** GitHub repository slug (owner/repo) targeted in cloud mode. */
  cloudRepo?: string;
  onCloudRepo?: (repo: string) => void;
  /** Remote branch name targeted in cloud mode. */
  cloudBranch?: string;
  onCloudBranch?: (branch: string) => void;
  /** The move waiting for the running turn (`AgentChatSession.pending_move`); "" = none. */
  pendingMove?: string;
}) {
  const t = useT();
  const pushToast = useEventStore((state) => state.pushToast);
  const host = useThreadActionsHost();
  const { info, loading, refresh } = useGitInfo(folder);
  const [menu, setMenu] = useState<"branch" | null>(null);
  const [switching, setSwitching] = useState(false);
  const [branchQuery, setBranchQuery] = useState("");
  const [remoteBranches, setRemoteBranches] = useState<GitHubBranches | null>(null);
  const [remoteLoading, setRemoteLoading] = useState(false);
  const branchAnchor = useRef<HTMLButtonElement | null>(null);

  const repo = Boolean(info?.is_repo);
  useEffect(() => onRepo?.(repo), [repo, onRepo]);
  const isCloud = isCloudTarget(computerId);
  const [review, setReview] = useState(false);
  useEffect(() => setReview(false), [remoteSessionId, computerId]);
  const effectiveCloudRepo = (cloudRepo || info?.github_repo || "").trim();

  // Fetch remote GitHub branches when targeting a GitHub repo in cloud mode.
  useEffect(() => {
    if (!isCloud || !effectiveCloudRepo) {
      setRemoteBranches(null);
      return;
    }
    const controller = new AbortController();
    setRemoteLoading(true);
    void fetchGitHubBranches(effectiveCloudRepo, controller.signal)
      .then((res) => { if (!controller.signal.aborted) setRemoteBranches(res); })
      .catch(() => { if (!controller.signal.aborted) setRemoteBranches(null); })
      .finally(() => { if (!controller.signal.aborted) setRemoteLoading(false); });
    return () => controller.abort();
  }, [isCloud, effectiveCloudRepo]);

  const worktreeDraft = draft && !isCloud && checkout === "worktree";

  // Remote branches for cloud mode (from GitHub API, falling back to local remote-tracking refs
  // only when the selected cloud repo matches the local folder's GitHub remote).
  const cloudBranchNames = useMemo(() => {
    if (!isCloud) return [] as string[];
    if (remoteBranches?.branches && remoteBranches.branches.length > 0) {
      return remoteBranches.branches;
    }
    if (info?.github_repo && effectiveCloudRepo && sameRepo(info.github_repo, effectiveCloudRepo)) {
      const seen = new Set<string>();
      const out: string[] = [];
      if (info.default_branch) {
        seen.add(info.default_branch);
        out.push(info.default_branch);
      }
      for (const ref of info.remote_branches ?? []) {
        const name = ref.includes("/") ? ref.split("/").slice(1).join("/") : ref;
        if (name && !seen.has(name)) {
          seen.add(name);
          out.push(name);
        }
      }
      return out;
    }
    return [] as string[];
  }, [isCloud, remoteBranches, info, effectiveCloudRepo]);

  const cloudDefaultBranch = remoteBranches?.default_branch
    || (info?.github_repo && effectiveCloudRepo && sameRepo(info.github_repo, effectiveCloudRepo)
      ? info.default_branch
      : "")
    || cloudBranchNames[0]
    || "";

  const shownBranch = isCloud
    ? (cloudBranch || cloudDefaultBranch || "")
    : (worktreeDraft ? base || info?.branch || "" : info?.branch || "");

  const allBranches = info?.branches ?? [];
  const branchNeedle = branchQuery.trim().toLowerCase();
  const branches = branchNeedle ? allBranches.filter((branch) => branch.name.toLowerCase().includes(branchNeedle)) : allBranches;
  const filteredCloudBranches = branchNeedle
    ? cloudBranchNames.filter((name) => name.toLowerCase().includes(branchNeedle))
    : cloudBranchNames;
  useEffect(() => { if (menu !== "branch") setBranchQuery(""); }, [menu]);

  const pickBranch = async (name: string) => {
    setMenu(null);
    if (isCloud) {
      // Never touch local git checkout when running in provider cloud.
      onCloudBranch?.(name);
      return;
    }
    if (worktreeDraft) { onBase(name === info?.branch ? "" : name); return; }
    if (!info || name === info.branch) return;
    setSwitching(true);
    try {
      const result = await prepareGit(folder, { mode: "switch_branch", branch: name, base: "" });
      if (result.message) pushToast("success", result.message);
    } catch (error) {
      pushToast("error", error instanceof Error ? error.message : String(error));
    } finally {
      setSwitching(false);
      refresh();
    }
  };

  const showBranchChip = isCloud ? Boolean(effectiveCloudRepo && (shownBranch || cloudBranchNames.length > 0)) : repo;
  const branchBusy = isCloud ? remoteLoading : (switching || loading);

  // Hangs under the composer card: tucked 16 px beneath it, narrower by the
  // card's corner radius on each side, its own corners rounded at the bottom.
  return <div className="relative mx-auto -mt-4 flex w-[calc(100%-2.75rem)] select-none items-center gap-2 rounded-b-2xl border border-t-0 border-border bg-sidebar pb-1 pe-2 ps-1 pt-5" data-testid="thread-branch-bar">
    {caption && host && folder && project && createPortal(
      <ThreadActions key={folder} folder={folder} projectPath={project.path} info={info} refresh={refresh} locked={locked || switching} />,
      host,
    )}
    <div className="flex min-w-0 flex-1 items-center gap-0.5">
      <ThreadMachineChip computerId={computerId} onChange={onComputer} draft={draft} locked={locked}
        provider={provider} pendingMove={pendingMove} className={BUTTON} />
      {remoteSessionId && computerId && !isCloud && <>
        <button type="button" className={BUTTON} title={t("computers.remote_files")} aria-label={t("computers.remote_files")}
          onClick={() => setReview(true)}><FolderGit2 className="size-3.5" /></button>
        {review && <RemoteCopy key={remoteSessionId} owner={{ session_id: remoteSessionId, computer_id: computerId }} onClose={() => setReview(false)} />}
      </>}
      <ThreadFolderChip folder={folder} project={project} projects={projects} info={info} draft={draft && (!fixedFolder || isCloud)}
        onProject={onProject} onConnect={onConnect} className={BUTTON}
        isCloud={isCloud} cloudRepo={effectiveCloudRepo} onCloudRepo={onCloudRepo} />
      {showBranchChip && <button ref={branchAnchor} type="button" className={BUTTON} disabled={switching || (!draft && locked)}
        aria-haspopup="menu" aria-expanded={menu === "branch"} data-testid="thread-branch"
        title={isCloud ? t("ide_threads.cloud_branch_heading") : worktreeDraft ? t("ide_threads.worktree_base_title") : locked ? t("ide_threads.agent_on_branch") : t("ide_threads.switch_branch")}
        onClick={() => { if (!isCloud) refresh(); setMenu(menu === "branch" ? null : "branch"); }}>
        {branchBusy ? <Loader2 aria-hidden className="h-3.5 w-3.5 shrink-0 animate-spin" /> : <GitBranch aria-hidden className="h-3.5 w-3.5 shrink-0" />}
        <span className="max-w-[220px] truncate font-mono">{worktreeDraft ? fill(t("ide_threads.from_branch"), { branch: shownBranch || "HEAD" }) : shownBranch || t("ide_git.detached")}</span>
        {!isCloud && info && info.dirty && !worktreeDraft && <span className="text-warning" title={t("ide_threads.uncommitted_changes")}>•</span>}
        <ChevronDown aria-hidden className="h-3 w-3 shrink-0" />
      </button>}
    </div>
    <ThreadPlanUsage platform={platform} className={BUTTON} />
    {contextSessionId && <ThreadContextRing sessionId={contextSessionId} live={context} running={locked} breakdownSupported={contextBreakdownSupported} className={BUTTON} />}
    {draft && repo && !isCloud && <button type="button" aria-pressed={checkout === "worktree"} data-testid="thread-worktree-toggle" disabled={worktreeOnly}
      className={cn(BUTTON, "shrink-0", checkout === "worktree" && "bg-secondary text-foreground")}
      title={t(worktreeOnly ? "ide_threads.also.hint" : "ide_threads.worktree_toggle_title")}
      onClick={() => onCheckout(checkout === "worktree" ? "current" : "worktree")}>
      <FolderGit2 aria-hidden className="h-3.5 w-3.5 shrink-0" />
      <span className="truncate">{t("ide_git.new_worktree")}</span>
      {checkout === "worktree" && <Check aria-hidden className="h-3 w-3 shrink-0" />}
    </button>}

    <ThreadPopover anchor={branchAnchor} open={menu === "branch"} onClose={() => setMenu(null)} label={t("ide_threads.branches")} side="top" width={300}>
      {(isCloud ? cloudBranchNames.length : allBranches.length) > 8 && (
        <ThreadMenuSearch value={branchQuery} onChange={setBranchQuery} placeholder={t("ide_threads.search_branches")} testId="thread-branch-search" />
      )}
      <div role="menu">
        <ThreadMenuHeading>
          {isCloud ? t("ide_threads.cloud_branch_heading") : worktreeDraft ? t("ide_threads.start_worktree_from") : t("ide_threads.switch_to")}
        </ThreadMenuHeading>
        {isCloud ? <>
          {filteredCloudBranches.map((name) => (
            <ThreadMenuItem key={name} icon={<GitBranch className="h-3.5 w-3.5" />}
              label={<span className="font-mono text-xs">{name}</span>}
              selected={name === shownBranch}
              hint={name === shownBranch ? <Check className="h-3.5 w-3.5" /> : name === cloudDefaultBranch ? t("ide_git.hint_default") : undefined}
              onSelect={() => void pickBranch(name)} />
          ))}
          {cloudBranchNames.length > 0 && filteredCloudBranches.length === 0 && (
            <p className="px-2 py-2 text-xs text-muted-foreground">{t("ide_threads.no_matches")}</p>
          )}
        </> : <>
          {branches.map((branch) => {
            const busyElsewhere = !worktreeDraft && Boolean(branch.worktree) && !branch.current;
            return <ThreadMenuItem key={branch.name} icon={<GitBranch className="h-3.5 w-3.5" />}
              label={<span className="font-mono text-xs">{branch.name}</span>}
              selected={branch.name === shownBranch}
              hint={branch.name === shownBranch ? <Check className="h-3.5 w-3.5" /> : busyElsewhere ? t("ide_threads.in_a_worktree") : branch.name === info?.default_branch ? t("ide_git.hint_default") : undefined}
              disabled={busyElsewhere}
              onSelect={() => void pickBranch(branch.name)} />;
          })}
          {info && allBranches.length === 0 && <p className="px-2 py-2 text-xs text-muted-foreground">{t("ide_threads.no_local_branches")}</p>}
          {allBranches.length > 0 && branches.length === 0 && <p className="px-2 py-2 text-xs text-muted-foreground">{t("ide_threads.no_matches")}</p>}
        </>}
      </div>
    </ThreadPopover>
  </div>;
}
