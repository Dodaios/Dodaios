import { useEffect, useState } from "react";
import { useT } from "@/i18n";
import { invalidatePullRequestState, seedPullRequestState } from "@/components/agentic/pullRequestStates";
import type { PullRequestState } from "@/components/agentic/sidePanel/git/gitOverviewApi";

export type Ref = { repo: string; number: number };
export type Agent = { thread: string; title: string; name: string; model: string };
type Actor = { login: string; avatarUrl?: string; __typename?: string } | null;
type Connection<T> = { nodes: T[]; totalCount: number };
export type Check = {
  name?: string; context?: string; status?: string; state?: string; conclusion?: string;
  detailsUrl?: string; targetUrl?: string;
};
type Rollup = { state: string; contexts: Connection<Check> };
export type Row = Ref & {
  title: string; author: Actor; updatedAt: string; createdAt: string;
  agents?: Agent[]; isDraft: boolean; mergeable: string; reviewDecision?: string;
  commits: { nodes: { commit: { statusCheckRollup: Rollup | null } }[] };
};
export type Note = { author: Actor; body: string; createdAt: string; url: string; state?: string };
export type Thread = {
  path: string; line: number | null; originalLine: number | null; diffSide: string;
  isResolved: boolean; isOutdated: boolean; comments: Connection<Note>;
  /** Absent from an older backend. */
  id?: string; viewerCanReply?: boolean; viewerCanResolve?: boolean; viewerCanUnresolve?: boolean;
};
export type Commit = { oid: string; messageHeadline: string; author: { name: string } | null; committedDate?: string; timestamp?: number; url?: string };
export type Detail = Row & {
  history?: { totalCount: number; nodes: { commit: Commit }[] };
  githubMain?: boolean | null; localMain?: boolean | null;
  login: string; body: string; state: string; headRefName: string; baseRefName: string;
  headRefOid: string; baseRefOid: string; additions: number; deletions: number;
  changedFiles: number; mergeStateStatus: string; viewerDidAuthor: boolean; viewerCanUpdate: boolean;
  viewerCanEnableAutoMerge: boolean; viewerCanDisableAutoMerge: boolean; partial: boolean;
  autoMergeRequest: { mergeMethod: string } | null; mergeQueueEntry: { position: number } | null;
  repository: {
    labels?: { nodes: { name: string; color?: string; description?: string | null }[] }; viewerPermission: string;
    squashMergeAllowed: boolean; mergeCommitAllowed: boolean; rebaseMergeAllowed: boolean; isPrivate?: boolean;
  };
  labels: { nodes: { name: string; color: string }[] };
  reviewRequests: { nodes: { requestedReviewer: { login?: string; avatarUrl?: string; __typename: string } | null }[] };
  comments: Connection<Note>; reviews: Connection<Note>; reviewThreads: Connection<Thread>;
  /** Absent from an older backend. */
  url?: string; mergedAt?: string | null; closedAt?: string | null; mergedBy?: Actor;
  headRef?: { id: string } | null; headRepository?: { nameWithOwner: string } | null;
  isMergeQueueEnabled?: boolean; isInMergeQueue?: boolean;
  /** A feature bet's prototype: looked at, never merged (the server refuses its merge). */
  neverMerged?: boolean;
};
export type LineNote = { path: string; line: number; side: "LEFT" | "RIGHT"; body: string };
export type FileChange = {
  filename: string; previous_filename?: string; status: string;
  additions: number; deletions: number; patch: string | null;
};
export type Page = { rows: Row[]; next: string | null; total: number; login: string };
export type Decision = { action: string; text?: string; method?: string; comments?: LineNote[]; thread?: string };
export type Artifact = {
  number: number; name: string; type: string; author: string | null; updatedAt: string | null;
  markdown: string | null; html: string | null;
};

const ROOT = "/api/agentic-ide/git/github/review";
export const keyOf = (ref: Ref) => ref.repo.toLowerCase() + "#" + ref.number;
export const urlOf = (ref: Ref) => "https://github.com/" + ref.repo + "/pull/" + ref.number;
export const revision = (pr: Detail) => ({
  repo: pr.repo, number: pr.number, head: pr.headRefOid, base: pr.baseRefOid,
});
export const rollup = (row: Row) => row.commits.nodes[0]?.commit.statusCheckRollup;

export function parseRef(raw: string): Ref | null {
  const match = /^(?:https:\/\/github\.com\/)?([\w-]+\/[\w.-]+)(?:\/pull\/|#)([1-9]\d{0,8})(?:\/files|\/commits|\/checks)?\/?(?:[?#].*)?$/i.exec(raw.trim());
  return match && ![".", ".."].includes(match[1].split("/")[1])
    ? { repo: match[1], number: Number(match[2]) } : null;
}

export async function read<T>(path: string, params: Record<string, string | number>, post?: object): Promise<T> {
  const query = new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)]));
  const result = await fetch(ROOT + path + "?" + query, post ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(post),
  } : { cache: "no-store" });
  if (!result.headers.get("content-type")?.includes("application/json")) throw new Error("unavailable");
  const value = await result.json();
  // A rejected field list is the request of a newer app than the server running it.
  if (!result.ok) throw new Error(value.detail === "Not Found" ? "unavailable" : typeof value.detail === "string" ? value.detail : "app_outdated");
  return value;
}

export const getInbox = (scope: string, after: string, search: string) =>
  read<Page>("/inbox", { scope, after, search });
function detailLiveState(pr: Detail): PullRequestState {
  if (pr.state === "MERGED") return "merged";
  if (pr.state === "CLOSED") return "closed";
  if (pr.isInMergeQueue || pr.mergeQueueEntry) return "queued";
  return pr.isDraft ? "draft" : "open";
}

/** `lean` leaves out the local git and main checks only the Code Review page shows. */
export const getDetail = async (pr: Ref, lean = false): Promise<Detail> => {
  const detail = await read<Detail>("/detail", { repo: pr.repo, number: pr.number, ...(lean ? { lean: 1 } : {}) });
  seedPullRequestState({
    repo: detail.repo || pr.repo,
    number: detail.number || pr.number,
    state: detailLiveState(detail),
    title: detail.title ?? "",
    url: detail.url || urlOf(pr),
    additions: detail.additions ?? 0,
    deletions: detail.deletions ?? 0,
  });
  return detail;
};
const prefetched = new Map<string, { at: number; answer: Promise<Detail> }>();
/** How long a read started by a click waits to be picked up by the tab it opened. */
const PREFETCH_MS = 15_000;

/** Start reading a pull request the moment its link is clicked, while its tab's code still loads. */
export function prefetchDetail(pr: Ref): void {
  const answer = getDetail(pr, true);
  // The tab that takes it reports a failure; an untaken one is just dropped.
  answer.catch(() => undefined);
  prefetched.set(keyOf(pr), { at: Date.now(), answer });
}

/** The read a click started for this pull request, once, if it is recent. */
export function takePrefetched(pr: Ref): Promise<Detail> | undefined {
  const hit = prefetched.get(keyOf(pr));
  prefetched.delete(keyOf(pr));
  return hit && Date.now() - hit.at < PREFETCH_MS ? hit.answer : undefined;
}

export const getFiles = (pr: Detail, page: number) =>
  read<{ rows: FileChange[] }>("/files", { ...revision(pr), page });
export const getArtifacts = (pr: Detail, page: number) =>
  read<{ rows: Artifact[]; more: boolean }>("/artifacts", { repo: pr.repo, number: pr.number, head: pr.headRefOid, page });
export const submit = async (pr: Detail, decision: Decision) => {
  const result = await read<{ ok: boolean; opened?: number }>("/submit", {}, { ...revision(pr), ...decision });
  invalidatePullRequestState({ repo: pr.repo, number: pr.number });
  return result;
};

export function useText() {
  const t = useT();
  return (key: string) => t("ide_review." + key);
}

export function errorKey(error: unknown) {
  const code = error instanceof Error ? error.message : "";
  return ["stale", "not_connected", "unreachable", "repo_missing", "rate_limited", "refused", "never_merged", "unavailable", "app_outdated"].includes(code)
    ? code : "failed";
}

function readList(key: string): string[] {
  try {
    const parsed = JSON.parse(localStorage.getItem(key) ?? "[]");
    if (Array.isArray(parsed)) return parsed.filter((s): s is string => typeof s === "string");
  } catch (error) { console.warn("Review preferences unavailable", error); }
  return [];
}

/** Switch storage scopes before painting, without remounting the inbox on login. */
export function useSavedList(key: string) {
  const [scope, setScope] = useState(key);
  const [values, set] = useState<string[]>(() => readList(key));
  if (scope !== key) {
    setScope(key);
    set(readList(key));
  }
  useEffect(() => {
    try {
      if (values.length) localStorage.setItem(key, JSON.stringify(values));
      else localStorage.removeItem(key);
    } catch (error) { console.warn("Cannot save review preferences", error); }
  }, [values, key]);
  return [values, set] as const;
}
