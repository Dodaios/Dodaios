import { translate } from "@/i18n";
import { useCallback, useEffect, useReducer, useRef, useSyncExternalStore } from "react";
import { requestConnect, spreadDelay } from "@/lib/connectBudget";
import { isWindowPaused, subscribeWindowActivity } from "@/lib/windowActivity";
import { alignedDelay, askThreadStatus, type ThreadStatusAnswer } from "./threadStatusBatch";
import { seedPullRequestStates, type PullRequestStateEntry } from "./pullRequestStates";
import type { CiStatus, PullRequestState } from "./sidePanel/git/gitOverviewApi";

export interface SessionGitHubStatus {
  repo: string;
  branch: string;
  url: string;
  published: boolean;
  owned: boolean;
  available: boolean;
  reason: string;
  fetched_at: number;
  state: "branch" | PullRequestState;
  number: number | null;
  ci: Omit<CiStatus, "state"> & { state: SessionCiState; states?: SessionCiState[] };
  ci_stale: boolean;
  merge_status?: string;
  review?: string;
  /** GitHub merges it by itself once everything it requires is met. Absent from an older backend. */
  auto_merge?: boolean;
  locked?: boolean;
  /** The pull request's title and size in changed lines. Absent from an older backend. */
  title?: string;
  additions?: number;
  deletions?: number;
  /** The session's other branches, newest first. Absent from an older backend. */
  others?: SessionGitHubStatus[];
  /** Branches of the session beyond the ones read; the count is then "N+". */
  more?: number;
}

export type SessionCiState = CiStatus["state"] | "cancelled" | "neutral" | "skipped"
  | "action_required" | "timed_out" | "startup_failure" | "stale" | "unknown"
  | "waiting" | "requested" | "expected" | "error";

/** What a pane header shows: the last answer, and whether it is still being confirmed. */
export interface PaneGitHub {
  status: SessionGitHubStatus | null;
  /**
   * The status is being read, or read again because the one on screen is old.
   * The header shows a spinner meanwhile instead of passing it off as current.
   */
  pending: boolean;
}

type Panes = Record<string, SessionGitHubStatus | null>;
interface Board {
  panes: Panes;
  /**
   * This window's clock when the backend last read the answer, or when a
   * failed refresh marked it unavailable; null before any answer. An answer
   * older than {@link FRESH_MS} spins until a newer one replaces it.
   */
  readAt: number | null;
  /** Panes without an answer that one is being read for; null before the backend answered. */
  waiting: ReadonlySet<string> | null;
}
type Entry = { board: Board; listeners: Set<() => void>; refresh: () => void; stop: () => void };

/**
 * An answer younger than this is shown as current while a newer one is read.
 * The backend keeps the tabs behind the front one younger than this.
 */
export const FRESH_MS = 120_000;
/**
 * While the backend reads a newer answer, the next request asks it to hold on
 * for that read this long, so the answer lands the moment the read does.
 */
const WAIT_S = 4;
/** After this many follow-ups a read that does not land is asked about less often. */
const MAX_FOLLOW_UPS = 30;
const POLL_MS = 20_000;
const MAX_BACKOFF_POLL_MS = 160_000;
const MAX_REMEMBERED_BOARDS = 200;

const UNKNOWN: Board = { panes: {}, readAt: null, waiting: null };
const NONE: ReadonlySet<string> = new Set();
const IDLE: PaneGitHub = { status: null, pending: false };
const entries = new Map<string, Entry>();
// Rows that stopped asking (their pull requests are finished) hear when one of
// those pull requests changed here, see `refreshPullRequest`.
const quietListeners = new Set<() => void>();
// Passive observers receive updates published by active pollers without starting a fetch of their own.
const passiveListeners = new Map<string, Set<() => void>>();
// A workspace's last answer outlives its listeners: a pane coming back on
// stage shows its branch at once, and the refresh follows. Bounded LRU.
const remembered = new Map<string, Board>();

function rememberBoard(key: string, board: Board): void {
  remembered.delete(key);
  remembered.set(key, board);
  while (remembered.size > MAX_REMEMBERED_BOARDS) {
    const oldest = remembered.keys().next().value;
    if (oldest === undefined) break;
    remembered.delete(oldest);
  }
}

const old = (readAt: number | null) => readAt === null || Date.now() - readAt > FRESH_MS;
/** GitHub's own answer about the branch is older than {@link FRESH_MS}. */
const outdated = (status: SessionGitHubStatus | null) =>
  status !== null && Date.now() - status.fetched_at * 1000 > FRESH_MS;

/** A thread's answers are kept under `thread:<session id>`, beside the workspaces'. */
const THREAD_PREFIX = "thread:";
/** The single entry a thread's answer has, in place of a pane's name. */
export const THREAD_ENTRY = "thread";
const threadOf = (key: string) => (key.startsWith(THREAD_PREFIX) ? key.slice(THREAD_PREFIX.length) : "");

function start(workspaceId: string): Entry {
  // What this window saw last is shown at once; once it is old it spins until
  // the backend has confirmed or replaced it.
  const entry: Entry = {
    board: remembered.get(workspaceId) ?? UNKNOWN, listeners: new Set(), refresh: () => {}, stop: () => {},
  };
  let disposed = false;
  let followUps = 0;
  let consecutiveFailures = 0;
  let controller: AbortController | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let cancelConnect: (() => void) | undefined;
  // A thread's question joins the others' in one batched request, so the rows
  // ask together on a shared grid instead of each with its own jitter.
  const thread = threadOf(workspaceId);
  const later = (delay: number) => (thread ? delay : spreadDelay(delay));

  const publish = (board: Board) => {
    entry.board = board;
    rememberBoard(workspaceId, board);
    const prEntries: PullRequestStateEntry[] = [];
    for (const status of Object.values(board.panes)) {
      if (!status) continue;
      for (const row of [status, ...(status.others ?? [])]) {
        if (!row.repo || row.number === null || row.state === "branch" || row.available === false) continue;
        prEntries.push({
          repo: row.repo,
          number: row.number,
          state: row.state,
          title: row.title ?? "",
          url: row.url || `https://github.com/${row.repo}/pull/${row.number}`,
          additions: row.additions ?? 0,
          deletions: row.deletions ?? 0,
        });
      }
    }
    if (prEntries.length > 0) seedPullRequestStates(prEntries);
    entry.listeners.forEach((listener) => listener());
    passiveListeners.get(workspaceId)?.forEach((listener) => listener());
  };
  const unavailable = (reason: string) => {
    publish({
      // Nothing is on its way any more: no header may keep spinning.
      readAt: Date.now(),
      waiting: NONE,
      panes: Object.fromEntries(Object.entries(entry.board.panes).map(([name, status]) => [
        name, status ? {
          ...status, available: false, reason,
          others: status.others?.map((other) => ({ ...other, available: false, reason })),
        } : null,
      ])),
    });
  };
  const isPaused = () => document.hidden || isWindowPaused();
  const schedule = (delay: number) => {
    clearTimeout(timer);
    cancelConnect?.();
    if (disposed || isPaused()) return;
    // The batch passes the connection budget once for all its threads.
    if (thread) timer = setTimeout(() => { void poll(); }, delay);
    else cancelConnect = requestConnect(() => { void poll(); }, delay);
  };
  const poll = async () => {
    if (disposed || controller || isPaused()) return;
    let refreshing = false;
    let failed = false;
    controller = new AbortController();
    const timeout = setTimeout(() => controller?.abort(), 30_000);
    try {
      // `instant`: answer from the last read at once; this header asks again.
      const wait = followUps ? WAIT_S : 0;
      const data = (thread
        ? await askThreadStatus(thread, wait, controller.signal)
        : await readSessionStatus(workspaceId, wait, controller.signal)) as ThreadStatusAnswer & { panes: Panes };
      if (disposed) return;
      // The backend answers with what it last read and reads on in the
      // background; an older backend answers only once it has read.
      refreshing = data.refreshing === true;
      const readAt = data.refreshing === undefined ? Date.now()
        : typeof data.age === "number" ? Date.now() - data.age * 1000 : null;
      const previous = entry.board.panes;
      const waitingSet = refreshing ? new Set(data.waiting ?? []) : NONE;
      // After logout/offline, keep a previously confirmed branch visible with
      // an unknown status. Never borrow identity across a checkout change.
      const panes: Panes = Object.fromEntries(Object.entries(data.panes).map(([name, status]) => {
        const before = previous[name];
        if (status?.owned && !status.available && before?.owned && before.published
          && status.repo === before.repo && status.branch === before.branch) {
          return [name, { ...status, published: true }];
        }
        return [name, status];
      }));
      // While the backend starts a fresh read after a restart or cache eviction,
      // keep the last known status on screen instead of blanking out PR icons.
      // For a thread the key is the session id itself so identity never changes;
      // for a workspace pane, preserve only on a cold board (age === null).
      if (refreshing) {
        for (const name of waitingSet) {
          if (!(name in panes) && name in previous && (Boolean(thread) || data.age === null)) {
            panes[name] = previous[name];
          }
        }
      }
      publish({ panes, readAt, waiting: waitingSet });
      // The backend's last read failed and nothing newer is being read: what
      // it holds is old, and says so instead of spinning.
      if (data.failed && !refreshing) {
        failed = true;
        unavailable(translate("ide_panes.github.refresh_failed"));
      }
    } catch {
      failed = true;
      if (!disposed) unavailable(translate("ide_panes.github.refresh_failed"));
    } finally {
      clearTimeout(timeout);
      controller = undefined;
      followUps = refreshing ? followUps + 1 : 0;
      consecutiveFailures = failed ? consecutiveFailures + 1 : 0;
      // Exponential backoff when offline/failing instead of hammering N threads every 20s.
      const baseDelay = failed
        ? Math.min(MAX_BACKOFF_POLL_MS, POLL_MS * 2 ** Math.min(3, consecutiveFailures - 1))
        : POLL_MS;
      // A follow-up waits on the backend for the read, so it is sent at once.
      const delay = !refreshing ? baseDelay : followUps <= MAX_FOLLOW_UPS ? 100 : 5_000;
      if (!disposed) timer = setTimeout(() => schedule(0), thread ? alignedDelay(delay) : spreadDelay(delay));
    }
  };
  const resume = () => {
    if (isPaused()) {
      clearTimeout(timer);
      cancelConnect?.();
      return;
    }
    // A suspended window must not present its last badge as live data: drawn
    // again now, an old one spins until the backend has confirmed it.
    if (old(entry.board.readAt)) publish({ ...entry.board });
    if (!controller) schedule(later(500));
  };
  document.addEventListener("visibilitychange", resume);
  window.addEventListener("online", resume);
  const unsubscribeActivity = subscribeWindowActivity(resume);
  entry.refresh = () => {
    consecutiveFailures = 0;
    if (!controller) schedule(later(120));
  };
  entry.stop = () => {
    disposed = true;
    clearTimeout(timer);
    cancelConnect?.();
    controller?.abort();
    document.removeEventListener("visibilitychange", resume);
    window.removeEventListener("online", resume);
    unsubscribeActivity();
  };
  // The backend answers from what it last read, so asking at once is cheap.
  schedule(later(120));
  return entry;
}

/** A workspace's panes, from `/session-status`. */
async function readSessionStatus(workspaceId: string, wait: number, signal: AbortSignal): Promise<ThreadStatusAnswer> {
  const query = new URLSearchParams({ workspace_id: workspaceId, instant: "1" });
  if (wait) query.set("wait", String(wait));
  const response = await fetch(`/api/agentic-ide/git/session-status?${query}`, { signal });
  if (!response.ok) throw new Error("GitHub status could not be refreshed.");
  return await response.json() as ThreadStatusAnswer;
}

function paneOf(board: Board, pane: string): PaneGitHub {
  if (pane in board.panes) {
    const status = board.panes[pane];
    // A status that could not be read says so instead of spinning.
    return { status, pending: old(board.readAt) || (outdated(status) && status?.available !== false) };
  }
  const pending = board.waiting === null || board.waiting.has(pane);
  return pending ? { status: null, pending } : IDLE;
}

/**
 * Follow one workspace's (or thread's) answers until the returned function is
 * called. The first listener starts the reads; the last one to leave stops them.
 */
function listen(workspaceId: string, listener: () => void, askNow = true): () => void {
  let entry = entries.get(workspaceId);
  if (!entry) {
    entry = start(workspaceId);
    entries.set(workspaceId, entry);
  } else if (askNow) {
    // A pane that joins a running workspace may reuse a closed pane's name;
    // the backend tells them apart, so it is asked at once rather than in
    // twenty seconds.
    entry.refresh();
  }
  const joined = entry;
  joined.listeners.add(listener);
  return () => {
    joined.listeners.delete(listener);
    if (!joined.listeners.size) {
      joined.stop();
      if (entries.get(workspaceId) === joined) entries.delete(workspaceId);
    }
  };
}

function listenQuietly(listener: () => void): () => void {
  quietListeners.add(listener);
  return () => { quietListeners.delete(listener); };
}

export function useSessionGitHubPane(workspaceId?: string, pane?: string, quiet = false): PaneGitHub {
  const subscribe = useCallback(
    (listener: () => void) => (!workspaceId ? () => {} : quiet ? listenQuietly(listener) : listen(workspaceId, listener)),
    [workspaceId, quiet],
  );
  // Before the first subscription, what this window saw last already paints.
  const snapshot = useCallback(
    () => workspaceId ? entries.get(workspaceId)?.board ?? remembered.get(workspaceId) ?? UNKNOWN : null,
    [workspaceId],
  );
  const board = useSyncExternalStore(subscribe, snapshot, () => null);
  if (!board || !pane) return IDLE;
  if (quiet) return { status: board.panes[pane] ?? null, pending: false };
  return paneOf(board, pane);
}

export function useSessionGitHub(workspaceId?: string, pane?: string): SessionGitHubStatus | null {
  return useSessionGitHubPane(workspaceId, pane).status;
}

const shows = (board: Board, repo: string, number: number) =>
  Object.values(board.panes).some((status) => status && [status, ...(status.others ?? [])]
    .some((row) => row.number === number && row.repo.toLowerCase() === repo.toLowerCase()));

/**
 * A pull request was changed from this window (closed, merged, reopened…):
 * every badge that shows it asks again now rather than on its next poll. The
 * backend has dropped its cached answer about it, so the next one is GitHub's.
 */
export function refreshPullRequest(repo: string, number: number): void {
  for (const [key, board] of remembered) {
    if (!shows(board, repo, number)) continue;
    const entry = entries.get(key);
    if (entry) {
      entry.refresh();
    } else {
      // A finished thread stopped asking; an unread answer makes it ask again.
      remembered.set(key, { ...board, readAt: null });
    }
  }
  quietListeners.forEach((listener) => listener());
}

/** The thread whose badge shows this pull request (one it opened), if this window has read one. */
export function threadShowing(repo: string, number: number): string {
  let found = "";
  for (const [key, board] of remembered) {
    if (key.startsWith(THREAD_PREFIX) && shows(board, repo, number)) found = threadOf(key);
  }
  return found;
}

/** Forget every remembered answer; tests only. */
export function resetSessionGitHubForTests() {
  remembered.clear();
}

/** Activity metadata that lets settled, idle sidebar threads stop 20-second polling. */
export interface ThreadGitHubActivity {
  running?: boolean;
  waiting?: boolean;
  updatedMs?: number;
}

const LIVE_PR_STATES: ReadonlySet<string> = new Set(["open", "draft", "queued"]);
/** Plain branches on recently active threads stay polled in case a PR is opened manually. */
const RECENT_BRANCH_MS = 10 * 60_000;

function isSettledThread(activity: ThreadGitHubActivity | undefined, board: Board | undefined): boolean {
  if (!activity || activity.updatedMs === undefined || !board) return false;
  if (activity.running || activity.waiting) return false;
  if (!(THREAD_ENTRY in board.panes) || board.readAt === null) return false;
  if (activity.updatedMs > board.readAt) return false;
  const status = board.panes[THREAD_ENTRY];
  if (!status) return Date.now() - activity.updatedMs >= RECENT_BRANCH_MS;
  const rows = [status, ...(status.others ?? [])];
  if (rows.some((row) => LIVE_PR_STATES.has(row.state))) return false;
  // When GitHub is offline/unavailable for an idle old thread, stop hammering
  // per-thread HTTP requests until the thread updates again.
  if (rows.some((row) => row.available === false)) {
    return Date.now() - activity.updatedMs >= RECENT_BRANCH_MS;
  }
  const hasPr = rows.some((row) => row.number !== null && row.state !== "branch");
  return hasPr || Date.now() - activity.updatedMs >= RECENT_BRANCH_MS;
}

/**
 * Passively read the latest GitHub status for a coding thread without starting
 * any network polling of its own (shares updates published by `ThreadHeader`
 * and sidebar rows).
 */
export function usePassiveThreadGitHub(sessionId?: string): SessionGitHubStatus | null {
  const key = sessionId ? `${THREAD_PREFIX}${sessionId}` : undefined;
  const subscribe = useCallback((listener: () => void) => {
    if (!key) return () => {};
    let set = passiveListeners.get(key);
    if (!set) {
      set = new Set();
      passiveListeners.set(key, set);
    }
    set.add(listener);
    return () => {
      set?.delete(listener);
      if (set?.size === 0) passiveListeners.delete(key);
    };
  }, [key]);
  const snapshot = useCallback(
    () => (key ? (entries.get(key)?.board ?? remembered.get(key))?.panes[THREAD_ENTRY] ?? null : null),
    [key],
  );
  return useSyncExternalStore(subscribe, snapshot, () => null);
}

/** The GitHub state of the branches an IDE thread's coding agent worked on. */
export function useThreadGitHub(sessionId?: string, activity?: ThreadGitHubActivity): PaneGitHub {
  const key = sessionId ? `${THREAD_PREFIX}${sessionId}` : undefined;
  const board = key ? entries.get(key)?.board ?? remembered.get(key) : undefined;
  const quiet = isSettledThread(activity, board);
  return useSessionGitHubPane(key, THREAD_ENTRY, quiet);
}

/** One answer the Agents board reads: a workspace's pane, or a thread. */
export interface GitHubTarget {
  /** The workspace's id, or `thread:<session id>`. */
  key: string;
  /** The pane's name, or {@link THREAD_ENTRY}. */
  pane: string;
  /**
   * Nothing about it can change by itself (its pull requests are merged and
   * its agent rests): what this window read last is shown and not read again.
   */
  quiet?: boolean;
}

export interface GitHubReading extends PaneGitHub {
  /** The backend has answered about this target, also when the answer is "no branch". */
  answered: boolean;
  /** This window's clock when that answer was read; null before any. */
  readAt: number | null;
}

export const threadGitHubTarget = (sessionId: string, quiet = false): GitHubTarget => ({
  key: `${THREAD_PREFIX}${sessionId}`, pane: THREAD_ENTRY, quiet,
});

/** Stands between the parts of a key; no workspace id or pane name holds a line break. */
const BREAK = "\n";

export const gitHubTargetId = (target: Pick<GitHubTarget, "key" | "pane">) => `${target.key}${BREAK}${target.pane}`;

/**
 * What this window last read about a target, without following it. The board
 * asks this first, to tell which threads still need following at all.
 */
export function peekGitHubReading(target: Pick<GitHubTarget, "key" | "pane">): GitHubReading {
  const board = entries.get(target.key)?.board ?? remembered.get(target.key) ?? UNKNOWN;
  return { ...paneOf(board, target.pane), answered: target.pane in board.panes, readAt: board.readAt };
}

/**
 * The GitHub state of many panes and threads at once, keyed by
 * {@link gitHubTargetId}. It shares the reads the pane headers and the thread
 * list already run, and a target that joins or leaves does not restart the
 * others.
 */
export function useGitHubReadings(targets: readonly GitHubTarget[]): Map<string, GitHubReading> {
  const [, redraw] = useReducer((count: number) => count + 1, 0);
  const followed = useRef(new Map<string, () => void>());
  const wanted = [...new Set(targets.filter((target) => !target.quiet).map((target) => target.key))].sort().join(BREAK);

  useEffect(() => {
    const keys = new Set(wanted ? wanted.split(BREAK) : []);
    for (const [key, leave] of followed.current) {
      if (keys.has(key)) continue;
      leave();
      followed.current.delete(key);
    }
    for (const key of keys) {
      if (!followed.current.has(key)) followed.current.set(key, listen(key, redraw, false));
    }
  }, [wanted]);
  useEffect(() => {
    const all = followed.current;
    return () => {
      all.forEach((leave) => leave());
      all.clear();
    };
  }, []);

  return new Map(targets.map((target) => [gitHubTargetId(target), peekGitHubReading(target)]));
}
