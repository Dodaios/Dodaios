import type { WorkspacePaneRow } from "@/lib/agenticIdeApi";
import { pullRequestsOf, type ThreadPullRequest } from "../threads/ThreadPullRequests";
import type { SessionCiState, SessionGitHubStatus } from "../useSessionGitHub";
import { PULL_REQUEST_TONE } from "../pullRequestTone";

/**
 * The pure half of the Agents board: where a coding agent's card stands and
 * what its footer says.
 *
 * Nobody moves a card by hand. Its column says what the agent does right now:
 *
 * - Building: it works.
 * - Waiting: it, or its pull request, goes on by itself. The agent waits for
 *   background tasks or one long command, or it has put its work down and the
 *   pull request still runs checks, waits for a review or merges by itself.
 * - Needs you: nothing moves without the person. The agent asks or failed, or
 *   its pull request is stuck while nobody works on it.
 * - Ready: the agent is done.
 *
 * Merged and closed work leaves Ready for the Finished list after a day.
 */

export type BoardColumn = "building" | "waiting" | "needs" | "ready";
export type BoardPlace = BoardColumn | "finished";

export const BOARD_COLUMNS: readonly BoardColumn[] = ["building", "waiting", "needs", "ready"];

/** A column's least width side by side, and the width from which its cards have room to spare. */
export const MIN_COLUMN_PX = 160;
export const ROOMY_COLUMN_PX = 208;

/** How the columns stand: one below the other, or side by side with tight or roomy cards. */
export type BoardFit = "stacked" | "tight" | "roomy";

/**
 * How the board fits a panel of this width. Every column is always in view:
 * side by side they share the width there is, so none is cut off at the edge,
 * and once that leaves one too narrow to read they are stacked.
 */
export function boardFit(width: number): BoardFit {
  const column = width / BOARD_COLUMNS.length;
  return column >= ROOMY_COLUMN_PX ? "roomy" : column >= MIN_COLUMN_PX ? "tight" : "stacked";
}

/** What the agent itself is doing. `waiting`: its turn is open, but it does nothing itself. */
export type BoardActivity = "working" | "waiting" | "attention" | "failed" | "idle";

/** The colour of a card's footer: its column's, or one that asks for a look. */
export type BoardTone = BoardColumn | "danger" | "merged" | "quiet";

/** The status tokens, and the board's own colour for Waiting (light and dark). */
export const BOARD_TONE_TEXT: Record<BoardTone, string> = {
  building: "text-accent",
  waiting: "text-[#bf3989] dark:text-[#f778ba]",
  needs: "text-warning",
  ready: "text-success",
  danger: "text-destructive",
  merged: PULL_REQUEST_TONE.merged,
  quiet: "text-muted-foreground",
};

/** How long settled work stays in view before it folds into Finished. */
export const REST_MS = 24 * 60 * 60 * 1000;

export interface BoardItem {
  /** `thread:<session id>` or `pane:<history id>`. */
  id: string;
  kind: "thread" | "pane";
  title: string;
  /** The coding CLI's id for its brand mark ("" when unknown) and its name. */
  agent: string;
  agentLabel: string;
  activity: BoardActivity;
  /** i18n key, under `ide_side_panel.agents`, of what the agent itself is doing. */
  activityKey: string;
  /** What it waits for while its activity is `waiting`. */
  waitingOn: string[];
  /** It rests with something the person has not looked at yet. */
  news: boolean;
  /** The project's name when several projects are listed, else "". */
  project: string;
  /** The worktree or workspace it runs in, shown while GitHub names no branch. */
  place: string;
  status: SessionGitHubStatus | null;
  /** The moment the card shows and is sorted by, in milliseconds. */
  atMs: number;
  /** When the agent itself last did something: how long its work has rested (0: unknown). */
  movedMs: number;
  thread?: { sessionId: string; projectId: string; startedBy: string; canArchive: boolean };
  pane?: WorkspacePaneRow;
}

export interface BoardVerdict {
  place: BoardPlace;
  /** i18n key, under `ide_side_panel.agents`, of the footer's words. */
  label: string;
  tone: BoardTone;
  /** The agent is at work: the footer leads with a spinner. */
  spin: boolean;
  /** Its pull requests, most pressing first. */
  requests: ThreadPullRequest[];
  /** The branch to name while it has no pull request. */
  branch: string;
}

const LIVE: ReadonlySet<string> = new Set(["open", "draft", "queued"]);
const FAILING: ReadonlySet<SessionCiState> = new Set<SessionCiState>([
  "failure", "error", "timed_out", "startup_failure", "action_required", "cancelled",
]);
const RUNNING: ReadonlySet<SessionCiState> = new Set<SessionCiState>([
  "pending", "running", "waiting", "requested", "expected",
]);
/** Branch names a repository's main line goes by. */
const TRUNKS: ReadonlySet<string> = new Set(["main", "master", "trunk", "develop"]);
/** GitHub's merge states that mean "nothing stands in the way". */
const MERGEABLE: ReadonlySet<string> = new Set(["clean", "has_hooks"]);

interface Stand {
  place: BoardPlace;
  label: string;
  tone: BoardTone;
}

/** Where an open pull request stands while its agent rests. */
function requestStand(request: ThreadPullRequest, row: SessionGitHubStatus | undefined): Stand {
  if (request.state === "draft") return { place: "ready", label: "status.draft", tone: "quiet" };
  if (request.state === "queued") return { place: "waiting", label: "status.queued", tone: "waiting" };
  // A status that could not be read says nothing about checks, reviews or the merge.
  if (!row || row.available === false) return { place: "ready", label: "status.open", tone: "quiet" };
  const ci: SessionCiState = row.ci.state;
  if (FAILING.has(ci)) return { place: "needs", label: "status.checks_failed", tone: "danger" };
  if (row.merge_status === "dirty") return { place: "needs", label: "status.conflicts", tone: "danger" };
  if (row.review === "changes_requested") return { place: "needs", label: "status.changes_requested", tone: "needs" };
  if (RUNNING.has(ci)) return { place: "waiting", label: "status.checks_running", tone: "waiting" };
  if (row.review === "review_required") return { place: "waiting", label: "status.awaiting_review", tone: "waiting" };
  if (row.auto_merge) return { place: "waiting", label: "status.auto_merge", tone: "waiting" };
  if (MERGEABLE.has(row.merge_status ?? "") || row.review === "approved") {
    return { place: "ready", label: "status.mergeable", tone: "ready" };
  }
  return { place: "ready", label: "status.open", tone: "ready" };
}

/**
 * What one pull request's own line says, whatever its state: an open one by
 * its checks, its review and its merge, a settled one by how it ended.
 * `label` is an i18n key under `ide_side_panel.agents`.
 */
export function pullRequestStand(request: ThreadPullRequest, status: SessionGitHubStatus | null): Pick<BoardVerdict, "label" | "tone"> {
  if (!LIVE.has(request.state)) return { label: `status.${request.state}`, tone: request.state === "merged" ? "merged" : "quiet" };
  const rows = status ? [status, ...(status.others ?? [])] : [];
  const { label, tone } = requestStand(request, rows.find((row) => row.number === request.number && row.repo === request.repo));
  return { label, tone };
}

/** Of several open pull requests, the one that asks for most decides. */
const PLACE_RANK: Record<BoardPlace, number> = { needs: 0, waiting: 1, ready: 2, building: 3, finished: 4 };

function restingStand(
  item: Pick<BoardItem, "activityKey" | "news" | "status">, requests: ThreadPullRequest[], rested: boolean,
): Stand {
  const rows = item.status ? [item.status, ...(item.status.others ?? [])] : [];
  const open = requests.filter((request) => LIVE.has(request.state))
    .map((request) => requestStand(request, rows.find((row) => row.number === request.number && row.repo === request.repo)))
    .sort((a, b) => PLACE_RANK[a.place] - PLACE_RANK[b.place]);
  if (open.length > 0) return open[0];
  const settled = requests[0];
  if (settled) {
    return {
      place: rested ? "finished" : "ready",
      label: `status.${settled.state}`,
      tone: settled.state === "merged" ? "merged" : "quiet",
    };
  }
  // A resting agent with nothing new stays quiet, so the fresh results stand out.
  return { place: "ready", label: item.activityKey, tone: item.news ? "ready" : "quiet" };
}

/**
 * Where a card stands and what its footer says.
 *
 * What the agent does decides first. Only while it rests do its pull requests
 * decide: an agent that works on a failed check is at work, not stuck.
 */
export function boardVerdict(
  item: Pick<BoardItem, "activity" | "activityKey" | "news" | "status" | "movedMs">, now: number,
): BoardVerdict {
  const { activity, activityKey, status } = item;
  const requests = pullRequestsOf(status);
  // By time alone: a look at a card must not be what makes it disappear. No known age is no rest.
  const rested = item.movedMs > 0 && now - item.movedMs >= REST_MS;
  const stand: Stand = activity === "working" ? { place: "building", label: activityKey, tone: "building" }
    : activity === "waiting" ? { place: "waiting", label: activityKey, tone: "waiting" }
    : activity === "attention" ? { place: "needs", label: activityKey, tone: "needs" }
    // A failure left alone for a day is put away.
    : activity === "failed" ? { place: rested ? "finished" : "needs", label: activityKey, tone: "danger" }
    : restingStand(item, requests, rested);

  // The branch is named while no pull request stands for it. The project's
  // own line says nothing about the work, so it is left out.
  const own = status && status.owned !== false && !TRUNKS.has(status.branch) ? status.branch : "";
  const branch = requests.length === 0 ? own : "";
  return { ...stand, spin: activity === "working", requests, branch };
}

/** The agent is doing something or wants the person: it stands above the resting ones. */
export function isActive(item: Pick<BoardItem, "activity">): boolean {
  return item.activity !== "idle";
}

const ACTIVITY_RANK: Record<BoardActivity, number> = { attention: 0, failed: 1, working: 2, waiting: 3, idle: 4 };

/**
 * A column's order: what asks for the person first, then work in progress,
 * then the newest. Whether a card was looked at does not count, so a click
 * never moves it.
 */
export function sortBoardItems<T extends Pick<BoardItem, "activity" | "atMs">>(items: T[]): T[] {
  return [...items].sort((a, b) => ACTIVITY_RANK[a.activity] - ACTIVITY_RANK[b.activity] || b.atMs - a.atMs);
}

/**
 * Nothing about this thread's GitHub state can change by itself: the backend
 * has answered since the thread last moved, the agent rests, and none of its
 * pull requests is still open. Such a thread is not asked about again.
 */
export function gitHubSettled(
  thread: { running: boolean; waiting: boolean; updatedMs: number },
  reading: { answered: boolean; readAt: number | null; status: SessionGitHubStatus | null } | undefined,
): boolean {
  if (!reading || !reading.answered || reading.readAt === null) return false;
  if (thread.running || thread.waiting || thread.updatedMs > reading.readAt) return false;
  const rows = reading.status ? [reading.status, ...(reading.status.others ?? [])] : [];
  return rows.every((row) => !LIVE.has(row.state));
}
