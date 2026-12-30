import { rollup, type Check, type Decision, type Detail, type Note } from "@/views/codeReview/api";

/** What one CI check says, folded to the states a reader acts on. */
export type CheckStatus = "success" | "failure" | "pending" | "action" | "skipped";

export interface PullRequestCheck {
  name: string;
  status: CheckStatus;
  url: string;
}

const FAILED = new Set(["FAILURE", "ERROR", "TIMED_OUT", "STARTUP_FAILURE", "CANCELLED"]);
const SKIPPED = new Set(["SKIPPED", "NEUTRAL", "STALE"]);

export function checkStatus(check: Check): CheckStatus {
  // A check run reports `status` until it ends, then `conclusion`; a commit status only `state`.
  const verdict = check.conclusion ?? (check.status && check.status !== "COMPLETED" ? "PENDING" : check.state) ?? "PENDING";
  if (verdict === "SUCCESS") return "success";
  if (FAILED.has(verdict)) return "failure";
  if (verdict === "ACTION_REQUIRED") return "action";
  if (SKIPPED.has(verdict)) return "skipped";
  return "pending";
}

export function checksOf(pr: Detail): PullRequestCheck[] {
  return (rollup(pr)?.contexts.nodes ?? []).map((check) => ({
    name: check.name || check.context || "",
    status: checkStatus(check),
    url: check.detailsUrl ?? check.targetUrl ?? "",
  }));
}

export type ChecksState = "none" | "pending" | "failing" | "passing";

export function checksState(checks: PullRequestCheck[]): ChecksState {
  if (checks.length === 0) return "none";
  if (checks.some((check) => check.status === "failure")) return "failing";
  if (checks.some((check) => check.status === "pending" || check.status === "action")) return "pending";
  return "passing";
}

/** The checks line beside the tabs, as an i18n key and its numbers. */
export function checksSummary(checks: PullRequestCheck[]): { key: string; vars: Record<string, number> } {
  const total = checks.length;
  const count = (status: CheckStatus) => checks.filter((check) => check.status === status).length;
  const failed = count("failure");
  const running = count("pending") + count("action");
  const passed = count("success");
  if (total === 0) return { key: "checks_none", vars: {} };
  if (failed > 0) return { key: "checks_failing", vars: { failed, total } };
  if (running > 0) return { key: "checks_running", vars: { running, total } };
  if (passed === total) return { key: "checks_all_passed", vars: { total } };
  return { key: "checks_passing", vars: { passed, total } };
}

/** Problems first, then what is still running, then what is done. */
export function groupChecks(checks: PullRequestCheck[]) {
  return {
    attention: checks.filter((check) => check.status === "failure" || check.status === "action"),
    running: checks.filter((check) => check.status === "pending"),
    done: checks.filter((check) => check.status === "success" || check.status === "skipped"),
  };
}

export type MergeMethod = "MERGE" | "SQUASH" | "REBASE";

/** The methods this repository allows, in GitHub's own order. */
export function mergeMethods(pr: Detail): MergeMethod[] {
  const repo = pr.repository;
  return ([["MERGE", repo.mergeCommitAllowed], ["SQUASH", repo.squashMergeAllowed], ["REBASE", repo.rebaseMergeAllowed]] as const)
    .filter(([, allowed]) => allowed).map(([method]) => method);
}

export function pickMergeMethod(allowed: MergeMethod[], saved: string | null): MergeMethod {
  return allowed.find((method) => method === saved) ?? allowed[0] ?? "MERGE";
}

/** Where the pull request stands on GitHub, the way GitHub's own symbol shows it. */
export type ShownState = "open" | "draft" | "queued" | "merged" | "closed";

export function shownState(pr: Detail): ShownState {
  if (pr.state === "MERGED") return "merged";
  if (pr.state === "CLOSED") return "closed";
  if (pr.isInMergeQueue || pr.mergeQueueEntry) return "queued";
  return pr.isDraft ? "draft" : "open";
}

/** The label that marks a pull request as waiting for a person's merge approval. */
export const APPROVAL_LABEL = "awaiting-approval";

export const canWrite = (pr: Detail) => ["ADMIN", "MAINTAIN", "WRITE"].includes(pr.repository.viewerPermission);

/**
 * The header's one prominent control, from where the pull request stands:
 * conflicts come first, a draft is made ready, a queued or armed merge is
 * only shown, unfinished checks arm auto-merge, and otherwise it merges.
 */
export type PrimaryControl = "merged" | "closed" | "never" | "resolve" | "ready" | "queued" | "armed" | "auto" | "merge" | null;

export function primaryControl(pr: Detail, checks: ChecksState): PrimaryControl {
  if (pr.state === "MERGED") return "merged";
  if (pr.state === "CLOSED") return "closed";
  // A feature bet's prototype is looked at, never merged: nothing here moves it toward a merge.
  // Put into the merge queue or armed for auto-merge all the same (on github.com), it may
  // merge: it shows that, and the way out (the queue's, auto-merge's) stays in the menu.
  if (pr.neverMerged) {
    if (pr.isInMergeQueue || pr.mergeQueueEntry) return "queued";
    return pr.autoMergeRequest ? "armed" : "never";
  }
  if (pr.mergeable === "CONFLICTING") return "resolve";
  if (pr.isDraft) return pr.viewerCanUpdate ? "ready" : null;
  if (pr.isInMergeQueue || pr.mergeQueueEntry) return "queued";
  if (pr.autoMergeRequest) return "armed";
  if (!canWrite(pr) || (mergeMethods(pr).length === 0 && !pr.isMergeQueueEnabled)) return null;
  if ((checks === "pending" || checks === "failing") && pr.viewerCanEnableAutoMerge) return "auto";
  return "merge";
}

/** Why GitHub would refuse a merge right now, or null when nothing stands in the way. */
export function mergeBlocked(pr: Detail): "blocked" | "behind" | null {
  if (pr.mergeStateStatus === "BLOCKED") return "blocked";
  if (pr.mergeStateStatus === "BEHIND") return "behind";
  return null;
}

/** The viewer's own latest verdict on this pull request is an approval. */
export function viewerApproved(pr: Detail): boolean {
  const own = pr.reviews.nodes
    .filter((review) => review.author?.login === pr.login && review.state && review.state !== "COMMENTED")
    .sort((a, b) => a.createdAt.localeCompare(b.createdAt));
  return own.at(-1)?.state === "APPROVED";
}

export const isBot = (author: Note["author"]) =>
  !!author && (author.__typename === "Bot" || author.login.endsWith("[bot]"));

export interface ConversationNote {
  author: Note["author"];
  body: string;
  createdAt: string;
  url: string;
}

/** One card of the conversation: a comment, a review, or a review thread with its replies. */
export interface ConversationItem {
  key: string;
  kind: "comment" | "review" | "thread";
  author: Note["author"];
  bot: boolean;
  createdAt: string;
  url: string;
  notes: ConversationNote[];
  state?: string;
  path?: string;
  /** A resolved review thread or a dismissed review: the filter hides it by default. */
  settled: boolean;
  outdated?: boolean;
  thread?: { id: string; canReply: boolean; canResolve: boolean; canUnresolve: boolean; more: number };
}

export function conversation(pr: Detail): ConversationItem[] {
  const single = (note: Note, kind: "comment" | "review", extra: Partial<ConversationItem> = {}): ConversationItem => ({
    key: `${kind}:${note.url || note.createdAt}`, kind, author: note.author, bot: isBot(note.author),
    createdAt: note.createdAt, url: note.url, notes: note.body.trim() ? [note] : [], settled: false, ...extra,
  });
  return [
    ...pr.comments.nodes.map((note) => single(note, "comment")),
    // An empty "commented" review only carries line comments, which are listed with their thread.
    ...pr.reviews.nodes.filter((review) => review.body.trim() || review.state !== "COMMENTED")
      .map((review) => single(review, "review", { state: review.state, settled: review.state === "DISMISSED" })),
    ...pr.reviewThreads.nodes.filter((thread) => thread.comments.nodes.length > 0).map((thread) => {
      const first = thread.comments.nodes[0];
      const line = thread.line ?? thread.originalLine;
      return {
        key: `thread:${thread.id ?? first.url}`, kind: "thread" as const, author: first.author, bot: isBot(first.author),
        createdAt: first.createdAt, url: first.url, notes: thread.comments.nodes,
        path: `${thread.path}${line ? `:${line}` : ""}`, settled: thread.isResolved, outdated: thread.isOutdated,
        thread: thread.id ? {
          id: thread.id, canReply: !!thread.viewerCanReply, canResolve: !!thread.viewerCanResolve,
          canUnresolve: !!thread.viewerCanUnresolve, more: thread.comments.totalCount - thread.comments.nodes.length,
        } : undefined,
      };
    }),
  ];
}

export interface CommentFilter {
  /** Show comments from bots. */
  bots: boolean;
  /** Show resolved threads and dismissed reviews. */
  settled: boolean;
}

export const showsItem = (item: ConversationItem, filter: CommentFilter) =>
  (filter.bots || !item.bot) && (filter.settled || !item.settled);

export type ReviewOutcome = "approved" | "changes-requested" | "commented" | "dismissed";

const OUTCOME: Record<string, ReviewOutcome> = {
  APPROVED: "approved", CHANGES_REQUESTED: "changes-requested", COMMENTED: "commented", DISMISSED: "dismissed",
};

export interface ReviewerEntry {
  login: string;
  avatarUrl?: string;
  outcome: ReviewOutcome | null;
  /** The verdict was given on an older head. */
  stale: boolean;
}

/** Everyone who reviewed, with their latest verdict, then everyone still asked to. */
export function reviewers(pr: Detail): ReviewerEntry[] {
  const latest = new Map<string, ReviewerEntry & { at: string }>();
  const newestCommit = (pr.history?.nodes ?? []).map(({ commit }) => commit.committedDate ?? "").sort().at(-1) ?? "";
  for (const review of pr.reviews.nodes) {
    const login = review.author?.login;
    const outcome = review.state ? OUTCOME[review.state] : undefined;
    if (!login || !outcome || login === pr.author?.login) continue;
    const known = latest.get(login);
    // A comment does not replace a verdict.
    if (known && (known.at > review.createdAt || (outcome === "commented" && known.outcome !== "commented"))) continue;
    latest.set(login, { login, avatarUrl: review.author?.avatarUrl, outcome, at: review.createdAt,
      stale: outcome === "approved" && !!newestCommit && review.createdAt < newestCommit });
  }
  const entries: ReviewerEntry[] = [...latest.values()].map(({ at: _at, ...entry }) => entry);
  for (const request of pr.reviewRequests.nodes) {
    const login = request.requestedReviewer?.login;
    if (!login || latest.has(login)) continue;
    entries.push({ login, avatarUrl: request.requestedReviewer?.avatarUrl, outcome: null, stale: false });
  }
  return entries;
}

export function ordered<T extends { createdAt: string }>(items: T[], order: "newest" | "oldest"): T[] {
  const sorted = [...items].sort((a, b) => a.createdAt.localeCompare(b.createdAt));
  return order === "newest" ? sorted.reverse() : sorted;
}

export interface TimelineEntry {
  key: string;
  at: string;
  kind: "opened" | "commit" | "comment" | "review" | "merged" | "closed";
  actor: string;
  text: string;
  url: string;
  sha?: string;
  state?: string;
  path?: string;
}

/** Everything that happened to the pull request, oldest first. */
export function timeline(pr: Detail): TimelineEntry[] {
  const entries: TimelineEntry[] = [
    { key: "opened", at: pr.createdAt, kind: "opened", actor: pr.author?.login ?? "", text: "", url: pr.url ?? "" },
    ...(pr.history?.nodes ?? []).map(({ commit }) => ({
      key: `commit:${commit.oid}`, at: commit.committedDate ?? "", kind: "commit" as const,
      actor: commit.author?.name ?? "", text: commit.messageHeadline, url: commit.url ?? "", sha: commit.oid,
    })),
    ...conversation(pr).map((item) => ({
      key: item.key, at: item.createdAt, kind: item.kind === "review" ? "review" as const : "comment" as const,
      actor: item.author?.login ?? "", text: item.notes[0]?.body ?? "", url: item.url, state: item.state, path: item.path,
    })),
  ];
  if (pr.state === "MERGED" && pr.mergedAt) {
    entries.push({ key: "merged", at: pr.mergedAt, kind: "merged", actor: pr.mergedBy?.login ?? "", text: "", url: "" });
  } else if (pr.state === "CLOSED" && pr.closedAt) {
    entries.push({ key: "closed", at: pr.closedAt, kind: "closed", actor: "", text: "", url: "" });
  }
  return entries.filter((entry) => entry.at).sort((a, b) => a.at.localeCompare(b.at));
}

/** `gh pr checkout` needs the repository when the terminal is not inside it. */
export const checkoutCommand = (pr: Detail) => `gh pr checkout ${pr.number} --repo ${pr.repo}`;

export const panelKey = (ref: { repo: string; number: number }) =>
  ["code-review", "panel", `${ref.repo.toLowerCase()}#${ref.number}`] as const;

/**
 * The pull request as it stands right after GitHub accepted `decision`, so the
 * tab shows the outcome at once while the fresh read runs behind it.
 */
/** A merge request is the approval the label waited for; the server takes it off. */
const approved = (pr: Detail): Detail =>
  ({ ...pr, labels: { nodes: pr.labels.nodes.filter((label) => label.name !== APPROVAL_LABEL) } });

export function settle(pr: Detail, decision: Decision, now = new Date().toISOString()): Detail {
  const text = decision.text?.trim() ?? "";
  const me = { login: pr.login };
  const note = (state?: string) => ({ author: me, body: text, createdAt: now, url: "", ...(state ? { state } : {}) });
  const threads = (change: (thread: Detail["reviewThreads"]["nodes"][number]) => Detail["reviewThreads"]["nodes"][number]) => ({
    ...pr.reviewThreads, nodes: pr.reviewThreads.nodes.map((thread) => (thread.id === decision.thread ? change(thread) : thread)),
  });
  switch (decision.action) {
    case "READY": return { ...pr, isDraft: false };
    case "DRAFT": return { ...pr, isDraft: true };
    case "ENABLE": return approved({ ...pr, autoMergeRequest: { mergeMethod: decision.method ?? "MERGE" } });
    case "DISABLE": return { ...pr, autoMergeRequest: null };
    // With a queue, GitHub queues it once its checks pass: until then auto-merge is on.
    case "MERGE": return pr.isMergeQueueEnabled ? approved({ ...pr, autoMergeRequest: { mergeMethod: decision.method ?? "MERGE" } })
      : { ...pr, state: "MERGED", mergedAt: now, mergedBy: me, autoMergeRequest: null };
    case "DEQUEUE": return { ...pr, isInMergeQueue: false, mergeQueueEntry: null, autoMergeRequest: null };
    case "CLOSE": return { ...pr, state: "CLOSED", closedAt: now };
    case "REOPEN": return { ...pr, state: "OPEN", closedAt: null };
    case "TITLE": return text ? { ...pr, title: text } : pr;
    case "BODY": return { ...pr, body: decision.text ?? "" };
    case "DELETE_BRANCH": return { ...pr, headRef: null };
    case "ADD_LABEL": {
      const color = pr.repository.labels?.nodes.find((label) => label.name === text)?.color ?? "";
      return { ...pr, labels: { nodes: [...pr.labels.nodes.filter((label) => label.name !== text), { name: text, color }] } };
    }
    case "REMOVE_LABEL": return { ...pr, labels: { nodes: pr.labels.nodes.filter((label) => label.name !== text) } };
    case "REVIEWER": return { ...pr, reviewRequests: { nodes: [...pr.reviewRequests.nodes, { requestedReviewer: { __typename: "User", login: text } }] } };
    case "NOTE": return { ...pr, comments: { nodes: [...pr.comments.nodes, note()], totalCount: pr.comments.totalCount + 1 } };
    case "APPROVE": case "REQUEST_CHANGES": case "COMMENT": {
      const state = decision.action === "APPROVE" ? "APPROVED" : decision.action === "REQUEST_CHANGES" ? "CHANGES_REQUESTED" : "COMMENTED";
      return { ...pr, reviews: { nodes: [...pr.reviews.nodes, note(state)], totalCount: pr.reviews.totalCount + 1 } };
    }
    case "REPLY": return { ...pr, reviewThreads: threads((thread) => ({
      ...thread, comments: { nodes: [...thread.comments.nodes, note()], totalCount: thread.comments.totalCount + 1 },
    })) };
    case "RESOLVE": return { ...pr, reviewThreads: threads((thread) => ({ ...thread, isResolved: true })) };
    case "UNRESOLVE": return { ...pr, reviewThreads: threads((thread) => ({ ...thread, isResolved: false })) };
    default: return pr;
  }
}
