import type { Detail } from "@/views/codeReview/api";

export const HEAD = "a".repeat(40);

/** An open, mergeable pull request with passing checks, as the detail route answers. */
export function detail(extra: Partial<Detail> = {}): Detail {
  return {
    repo: "org/app", number: 12, title: "Add a panel", state: "OPEN", body: "Why", login: "me",
    author: { login: "sam" }, createdAt: "2026-12-01T08:00:00Z", updatedAt: "2026-12-01T09:00:00Z",
    isDraft: false, mergeable: "MERGEABLE", mergeStateStatus: "CLEAN", reviewDecision: "APPROVED",
    headRefName: "feature/panel", baseRefName: "main", headRefOid: HEAD, baseRefOid: "b".repeat(40),
    additions: 10, deletions: 2, changedFiles: 3, viewerDidAuthor: false, viewerCanUpdate: true,
    viewerCanEnableAutoMerge: true, viewerCanDisableAutoMerge: false, partial: false,
    autoMergeRequest: null, mergeQueueEntry: null,
    repository: { viewerPermission: "WRITE", squashMergeAllowed: true, mergeCommitAllowed: true, rebaseMergeAllowed: false },
    labels: { nodes: [] }, reviewRequests: { nodes: [] },
    comments: { nodes: [], totalCount: 0 }, reviews: { nodes: [], totalCount: 0 }, reviewThreads: { nodes: [], totalCount: 0 },
    commits: { nodes: [{ commit: { statusCheckRollup: { state: "SUCCESS", contexts: { totalCount: 2, nodes: [
      { name: "test", status: "COMPLETED", conclusion: "SUCCESS" },
      { context: "deploy", state: "SUCCESS" },
    ] } } } }] },
    ...extra,
  };
}
