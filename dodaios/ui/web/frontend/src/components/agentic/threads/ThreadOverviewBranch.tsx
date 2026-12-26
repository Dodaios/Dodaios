import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronRight,
  GitBranch,
  GitMerge,
  GitPullRequestArrow,
  GitPullRequestClosed,
  GitPullRequestDraft,
  Loader2,
  Search,
  type LucideIcon,
} from "lucide-react";
import { fill, useT } from "@/i18n";
import { switchBranch } from "@/lib/gitApi";
import { cn } from "@/lib/utils";
import { useEventStore } from "@/store/events";
import { folderViewId } from "@/store/panelWorkspace";
import { PULL_REQUEST_TONE } from "../pullRequestTone";
import { fetchGitOverview, type BranchRow, type RepoOverview } from "../sidePanel/git/gitOverviewApi";
import type { SessionGitHubStatus } from "../useSessionGitHub";

export type BranchStatusKind = "default" | "merged" | "queued" | "open" | "draft" | "closed" | "unmerged";

export interface BranchVisualStatus {
  kind: BranchStatusKind;
  /** Whether this status comes from local git or a GitHub pull request. */
  source: "local" | "github";
  icon: LucideIcon;
  tone: string;
  labelKey: string;
  /** Target branch when merged (e.g. "main"). */
  mergedTarget?: string;
  /** Pull request number when linked to a PR. */
  prNumber?: number;
  /** Commits ahead of the default branch, when known and > 0. */
  aheadOfBase?: number;
}

/**
 * Resolve the visual status and icon for a local branch.
 *
 * Uses local git merge facts (`merged_into`) as well as PR state so locally
 * merged branches (without a remote PR) still show the merged icon. Local-only
 * states stay neutral gray so they are visually distinct from GitHub PR states.
 */
export function branchVisualStatus(row: BranchRow, defaultBranch: string): BranchVisualStatus {
  const isDefault = !row.remote_only && Boolean(defaultBranch) && row.name === defaultBranch;
  if (isDefault) {
    return {
      kind: "default",
      source: "local",
      icon: GitBranch,
      tone: "text-muted-foreground",
      labelKey: "ide_threads.overview.branch_status_default",
    };
  }

  const topPr = row.pull_requests[0] ?? null;
  const prMerged = row.merged_into.find((entry) => entry.via === "pull_request") ?? null;
  const localMerged = row.merged_into.find((entry) => entry.via === "git") ?? null;
  const isGitHubMerged = Boolean(prMerged) || topPr?.state === "merged";
  if (isGitHubMerged || localMerged) {
    const merged = prMerged ?? localMerged;
    return {
      kind: "merged",
      source: isGitHubMerged ? "github" : "local",
      icon: GitMerge,
      tone: isGitHubMerged ? PULL_REQUEST_TONE.merged : "text-muted-foreground",
      labelKey: "ide_threads.overview.branch_status_merged",
      mergedTarget: merged?.target || defaultBranch || undefined,
      prNumber: prMerged?.number ?? (topPr?.state === "merged" ? topPr.number : undefined),
    };
  }

  const aheadOfBase = typeof row.base_ahead === "number" && row.base_ahead > 0 ? row.base_ahead : undefined;

  if (topPr?.state === "queued") {
    return {
      kind: "queued",
      source: "github",
      icon: GitPullRequestArrow,
      tone: PULL_REQUEST_TONE.queued,
      labelKey: "ide_threads.overview.branch_status_queued",
      prNumber: topPr.number,
      aheadOfBase,
    };
  }

  if (topPr?.state === "open") {
    return {
      kind: "open",
      source: "github",
      icon: GitPullRequestArrow,
      tone: PULL_REQUEST_TONE.open,
      labelKey: "ide_threads.overview.branch_status_open",
      prNumber: topPr.number,
      aheadOfBase,
    };
  }

  if (topPr?.state === "draft") {
    return {
      kind: "draft",
      source: "github",
      icon: GitPullRequestDraft,
      tone: PULL_REQUEST_TONE.draft,
      labelKey: "ide_threads.overview.branch_status_draft",
      prNumber: topPr.number,
      aheadOfBase,
    };
  }

  if (topPr?.state === "closed") {
    return {
      kind: "closed",
      source: "github",
      icon: GitPullRequestClosed,
      tone: PULL_REQUEST_TONE.closed,
      labelKey: "ide_threads.overview.branch_status_closed",
      prNumber: topPr.number,
      aheadOfBase,
    };
  }

  return {
    kind: "unmerged",
    source: "local",
    icon: GitPullRequestArrow,
    tone: "text-muted-foreground",
    labelKey: "ide_threads.overview.branch_status_unmerged",
    aheadOfBase,
  };
}

/** Fallback visual status before `/git/overview` has loaded, using thread GitHub status if known. */
export function fallbackBranchVisualStatus(
  branch: string,
  githubStatus: SessionGitHubStatus | null,
): BranchVisualStatus {
  if (githubStatus?.owned && githubStatus.branch === branch) {
    if (githubStatus.state === "merged") {
      return {
        kind: "merged",
        source: "github",
        icon: GitMerge,
        tone: PULL_REQUEST_TONE.merged,
        labelKey: "ide_threads.overview.branch_status_merged",
        prNumber: githubStatus.number ?? undefined,
      };
    }
    if (githubStatus.state === "open") {
      return {
        kind: "open",
        source: "github",
        icon: GitPullRequestArrow,
        tone: PULL_REQUEST_TONE.open,
        labelKey: "ide_threads.overview.branch_status_open",
        prNumber: githubStatus.number ?? undefined,
      };
    }
    if (githubStatus.state === "draft") {
      return {
        kind: "draft",
        source: "github",
        icon: GitPullRequestDraft,
        tone: PULL_REQUEST_TONE.draft,
        labelKey: "ide_threads.overview.branch_status_draft",
        prNumber: githubStatus.number ?? undefined,
      };
    }
    if (githubStatus.state === "closed") {
      return {
        kind: "closed",
        source: "github",
        icon: GitPullRequestClosed,
        tone: PULL_REQUEST_TONE.closed,
        labelKey: "ide_threads.overview.branch_status_closed",
        prNumber: githubStatus.number ?? undefined,
      };
    }
    if (githubStatus.state === "queued") {
      return {
        kind: "queued",
        source: "github",
        icon: GitPullRequestArrow,
        tone: PULL_REQUEST_TONE.queued,
        labelKey: "ide_threads.overview.branch_status_queued",
        prNumber: githubStatus.number ?? undefined,
      };
    }
  }
  return {
    kind: "default",
    source: "local",
    icon: GitBranch,
    tone: "text-muted-foreground",
    labelKey: "ide_threads.overview.branch_status_default",
  };
}

/** Local branches sorted for the picker: current first, then default, then newest commit. */
export function sortLocalBranches(branches: readonly BranchRow[], defaultBranch: string): BranchRow[] {
  return branches
    .filter((row) => !row.remote_only)
    .slice()
    .sort((a, b) => {
      if (a.current !== b.current) return a.current ? -1 : 1;
      const aDefault = Boolean(defaultBranch) && a.name === defaultBranch;
      const bDefault = Boolean(defaultBranch) && b.name === defaultBranch;
      if (aDefault !== bDefault) return aDefault ? -1 : 1;
      return (b.committed_at || 0) - (a.committed_at || 0) || a.name.localeCompare(b.name);
    });
}

/** Last successful overview per workspace key so reopening the card never flashes empty. */
const OVERVIEW_CACHE = new Map<string, RepoOverview>();

export function resetThreadOverviewBranchCache(): void {
  OVERVIEW_CACHE.clear();
}

const SEARCH_THRESHOLD = 6;
const POLL_MS = 20_000;

const ROW_CLASS = cn(
  "flex min-h-8 w-full min-w-0 items-center gap-2.5 rounded-md px-2 py-1.5 text-left text-sm text-foreground transition-colors",
  "hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
  "disabled:cursor-default disabled:opacity-45 disabled:hover:bg-transparent",
);

export function ThreadOverviewBranch({
  folder,
  workspaceId,
  fallbackBranch,
  githubStatus,
  stamp,
  running,
  onScreen,
  onOpenGitTab,
  onBranchSwitched,
}: {
  folder: string;
  workspaceId: string | null;
  fallbackBranch: string;
  githubStatus: SessionGitHubStatus | null;
  stamp: number;
  running: boolean;
  onScreen: boolean;
  onOpenGitTab: () => void;
  onBranchSwitched?: () => void;
}) {
  const t = useT();
  const pushToast = useEventStore((state) => state.pushToast);
  // Target the thread's own folder (including a worktree) whenever we have one.
  const gitWorkspaceId = useMemo(
    () => (folder ? folderViewId(folder) : workspaceId ?? ""),
    [folder, workspaceId],
  );

  const [reading, setReading] = useState<{ key: string; overview: RepoOverview } | null>(() => {
    const cached = gitWorkspaceId ? OVERVIEW_CACHE.get(gitWorkspaceId) : undefined;
    return cached ? { key: gitWorkspaceId, overview: cached } : null;
  });
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState("");
  const [switching, setSwitching] = useState<string | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  const overview = reading?.key === gitWorkspaceId ? reading.overview : (gitWorkspaceId ? OVERVIEW_CACHE.get(gitWorkspaceId) ?? null : null);

  const load = useCallback(() => {
    if (!gitWorkspaceId) return;
    let active = true;
    setLoading(true);
    fetchGitOverview(gitWorkspaceId)
      .then((next) => {
        if (!active) return;
        OVERVIEW_CACHE.set(gitWorkspaceId, next);
        setReading({ key: gitWorkspaceId, overview: next });
      })
      .catch((error: unknown) => {
        // Keep the last known branch name; the row still opens the Git tab.
        console.debug("thread overview: git overview unavailable", error);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [gitWorkspaceId]);

  useEffect(() => {
    setOpen(false);
    setQuery("");
  }, [gitWorkspaceId]);

  useEffect(() => {
    if (!gitWorkspaceId || !onScreen) return;
    const cancel = load();
    const timer = running ? window.setInterval(load, POLL_MS) : undefined;
    const onShown = () => {
      if (!document.hidden) load();
    };
    document.addEventListener("visibilitychange", onShown);
    window.addEventListener("focus", onShown);
    return () => {
      cancel?.();
      if (timer !== undefined) window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onShown);
      window.removeEventListener("focus", onShown);
    };
  }, [gitWorkspaceId, stamp, running, onScreen, load]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open]);

  const localBranches = useMemo(
    () => (overview?.available ? sortLocalBranches(overview.branches, overview.default_branch) : []),
    [overview],
  );

  const currentRow = useMemo(
    () => localBranches.find((row) => row.current) ?? localBranches.find((row) => row.name === (overview?.branch || fallbackBranch)) ?? null,
    [localBranches, overview?.branch, fallbackBranch],
  );

  const branchName = (overview?.available ? overview.branch : "") || fallbackBranch;
  const defaultBranch = overview?.available ? overview.default_branch : "";
  const currentVisual = currentRow
    ? branchVisualStatus(currentRow, defaultBranch)
    : fallbackBranchVisualStatus(branchName, githubStatus);

  const CurrentIcon = currentVisual.icon;

  const filtered = useMemo(() => {
    const trimmed = query.trim().toLowerCase();
    if (!trimmed) return localBranches;
    return localBranches.filter((row) => row.name.toLowerCase().includes(trimmed));
  }, [localBranches, query]);

  const handleToggle = () => {
    if (!gitWorkspaceId) {
      onOpenGitTab();
      return;
    }
    const next = !open;
    setOpen(next);
    if (next) {
      setQuery("");
      load();
    }
  };

  const handleSwitch = async (row: BranchRow) => {
    if (!gitWorkspaceId || row.current || switching) return;
    if (row.worktree) return;
    setSwitching(row.name);
    try {
      await switchBranch(gitWorkspaceId, row.name);
      setOpen(false);
      load();
      onBranchSwitched?.();
    } catch (error: unknown) {
      const message = error instanceof Error ? error.message : String(error);
      pushToast("error", message);
    } finally {
      setSwitching(null);
    }
  };

  const showStatusBadge = Boolean(branchName) && currentVisual.kind !== "default";
  const statusShortText =
    currentVisual.kind === "unmerged" && currentVisual.aheadOfBase
      ? `${t(currentVisual.labelKey)} · +${currentVisual.aheadOfBase}`
      : t(currentVisual.labelKey);

  const triggerTitle = currentVisual.mergedTarget
    ? `${branchName} · ${fill(t("ide_threads.overview.branch_merged_into"), { target: currentVisual.mergedTarget })}`
    : branchName
      ? `${branchName} · ${t(currentVisual.labelKey)}`
      : fill(t("ide_threads.overview.open_tab"), { tab: t("ide_side_panel.tabs.git") });

  return (
    <div className="min-w-0">
      <button
        type="button"
        title={triggerTitle}
        aria-expanded={open}
        aria-haspopup="listbox"
        data-testid="thread-overview-git"
        data-branch-status={currentVisual.kind}
        data-branch-source={currentVisual.source}
        onClick={handleToggle}
        className={ROW_CLASS}
      >
        <span className={cn("flex h-4 w-4 shrink-0 items-center justify-center", currentVisual.tone)}>
          <CurrentIcon aria-hidden className="h-4 w-4" />
        </span>
        <span className="shrink-0">{t("ide_side_panel.tabs.git")}</span>
        <span className="ml-auto flex min-w-0 items-center gap-1.5 pl-2 text-xs text-muted-foreground">
          {showStatusBadge && (
            <span
              data-testid="thread-overview-branch-status"
              className={cn("shrink-0 text-[11px] font-medium", currentVisual.tone)}
            >
              {statusShortText}
            </span>
          )}
          {branchName && (
            <span
              data-testid="thread-overview-branch"
              className="truncate font-mono text-[11px]"
              title={branchName}
            >
              {branchName}
            </span>
          )}
          {gitWorkspaceId && (
            <ChevronDown
              aria-hidden
              className={cn("h-3.5 w-3.5 shrink-0 text-muted-foreground/75 transition-transform", open && "rotate-180")}
            />
          )}
        </span>
      </button>

      {open && (
        <div
          data-testid="thread-overview-branch-menu"
          className="mx-1 mb-1 mt-0.5 overflow-hidden rounded-lg border border-border/80 bg-background/70"
        >
          {localBranches.length >= SEARCH_THRESHOLD && (
            <div className="flex items-center gap-1.5 border-b border-border/60 px-2 py-1.5">
              <Search aria-hidden className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
              <input
                ref={searchRef}
                type="text"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder={t("ide_threads.overview.search_branches")}
                aria-label={t("ide_threads.overview.search_branches")}
                data-testid="thread-overview-branch-search"
                className="w-full min-w-0 bg-transparent text-xs text-foreground placeholder:text-muted-foreground focus:outline-none"
              />
            </div>
          )}

          <div
            role="listbox"
            aria-label={t("ide_threads.overview.local_branches")}
            className="max-h-52 overflow-y-auto overscroll-contain p-1 scrollbar-jarvis"
          >
            {loading && localBranches.length === 0 ? (
              <div className="flex items-center gap-2 px-2 py-2 text-xs text-muted-foreground">
                <Loader2 aria-hidden className="h-3.5 w-3.5 animate-spin" />
                <span>{t("ide_threads.overview.loading_branches")}</span>
              </div>
            ) : filtered.length === 0 ? (
              <div className="px-2 py-2 text-xs text-muted-foreground">
                {t("ide_threads.overview.no_local_branches")}
              </div>
            ) : (
              filtered.map((row) => {
                const visual = branchVisualStatus(row, defaultBranch);
                const RowIcon = visual.icon;
                const inWorktree = Boolean(row.worktree) && !row.current;
                const isSwitching = switching === row.name;
                const disabled = row.current || inWorktree || switching !== null;
                const rowTip = inWorktree
                  ? fill(t("ide_threads.overview.branch_in_worktree"), { path: row.worktree })
                  : visual.mergedTarget
                    ? fill(t("ide_threads.overview.branch_merged_into"), { target: visual.mergedTarget })
                    : t(visual.labelKey);

                const badgeText = inWorktree
                  ? t("ide_threads.overview.branch_badge_worktree")
                  : visual.kind === "default"
                    ? row.current
                      ? t("ide_threads.overview.branch_badge_current")
                      : t("ide_threads.overview.branch_status_default")
                    : visual.kind === "unmerged" && visual.aheadOfBase
                      ? `${t(visual.labelKey)} +${visual.aheadOfBase}`
                      : t(visual.labelKey);

                return (
                  <button
                    key={row.name}
                    type="button"
                    role="option"
                    aria-selected={row.current}
                    disabled={disabled}
                    title={rowTip}
                    data-testid="thread-overview-branch-item"
                    data-branch={row.name}
                    data-status={visual.kind}
                    data-source={visual.source}
                    onClick={() => void handleSwitch(row)}
                    className={cn(
                      "flex min-h-7 w-full min-w-0 items-center gap-2 rounded-md px-2 py-1 text-left text-xs transition-colors",
                      row.current
                        ? "bg-secondary/80 text-foreground"
                        : "text-foreground hover:bg-secondary",
                      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
                      "disabled:cursor-default",
                      inWorktree && "opacity-60 hover:bg-transparent",
                    )}
                  >
                    <span className={cn("flex h-3.5 w-3.5 shrink-0 items-center justify-center", visual.tone)}>
                      {isSwitching ? (
                        <Loader2 aria-hidden className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <RowIcon aria-hidden className="h-3.5 w-3.5" />
                      )}
                    </span>
                    <span className={cn("min-w-0 flex-1 truncate font-mono text-[11px]", row.current && "font-semibold")}>
                      {row.name}
                    </span>
                    <span
                      className={cn(
                        "shrink-0 whitespace-nowrap text-[10px]",
                        inWorktree || visual.kind === "default" ? "text-muted-foreground" : visual.tone,
                      )}
                    >
                      {badgeText}
                    </span>
                    {row.current && <Check aria-hidden className="h-3 w-3 shrink-0 text-accent" />}
                  </button>
                );
              })
            )}
          </div>

          <div className="border-t border-border/60 p-1">
            <button
              type="button"
              data-testid="thread-overview-open-git-tab"
              onClick={() => {
                setOpen(false);
                onOpenGitTab();
              }}
              className="flex min-h-7 w-full items-center gap-2 rounded-md px-2 py-1 text-left text-xs text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
            >
              <span className="min-w-0 flex-1 truncate">
                {fill(t("ide_threads.overview.open_tab"), { tab: t("ide_side_panel.tabs.git") })}
              </span>
              <ChevronRight aria-hidden className="h-3.5 w-3.5 shrink-0" />
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
