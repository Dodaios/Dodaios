import { createContext, useContext, useSyncExternalStore } from "react";
import type { AgentChatSession } from "@/lib/agentChatApi";
import type { IdeProject } from "@/lib/agenticIdeApi";
import { createAgentChatStore, type ProviderOption } from "@/store/agentChat";
import { fill, translate } from "@/i18n";

/**
 * The pure half of the IDE's thread layout: which project a thread belongs
 * to, what it is called, and what state its row shows.
 *
 * A thread is one agent-chat session on the IDE's own surface (`agent`): a
 * coding CLI driven through its own binary, so its tools, skills, MCP servers
 * and login are the CLI's, and the conversation is the CLI's own session.
 */

/** The IDE threads' chat store — one socket, one draft, one session list. */
export const useThreadChatStore = createAgentChatStore("agent", "threads");

/** A thread chat store: the main one, or a side column's own. */
export type ThreadChatStore = typeof useThreadChatStore;

/**
 * The store a thread view and its composer talk to. The main column uses the
 * default; every side column provides its own, so each holds its own socket
 * and conversation while they sit next to each other.
 */
export const ThreadChatContext = createContext<ThreadChatStore>(useThreadChatStore);

export function useThreadChat(): ThreadChatStore {
  return useContext(ThreadChatContext);
}

/** What a dragged thread row carries: its session id, so only a thread is a valid drop. */
export const THREAD_DRAG_MIME = "application/x-jarvis-thread";
/** The dragged thread's project, carried next to its session id. */
export const THREAD_PROJECT_DRAG_MIME = "application/x-jarvis-thread-project";

/**
 * The thread being dragged right now. A drag's data can only be read on the
 * drop, but the thread columns must know during the drag whether it is
 * already on screen, so the row says it here too.
 */
let draggedThreadId: string | null = null;

const draggedThreadListeners = new Set<() => void>();

export function setDraggedThread(sessionId: string | null): void {
  if (draggedThreadId === sessionId) return;
  draggedThreadId = sessionId;
  for (const listener of draggedThreadListeners) listener();
}

export function draggedThread(): string | null {
  return draggedThreadId;
}

/** The thread being dragged right now, for a view that shows where it can be dropped. */
export function useDraggedThread(): string | null {
  return useSyncExternalStore((listener) => {
    draggedThreadListeners.add(listener);
    return () => { draggedThreadListeners.delete(listener); };
  }, draggedThread);
}

/** How a row in the thread list reads at a glance. */
export type ThreadStatus = "question" | "approval" | "running" | "unseen" | "idle";

/** What a thread is called in the list and its header. */
export function threadTitle(session: Pick<AgentChatSession, "title" | "cli_title"> | null | undefined): string {
  const raw = session?.cli_title?.trim() || session?.title?.trim() || "";
  return compactTitle(raw) || translate("ide_threads.new_thread");
}

/**
 * Whether a coding thread is still showing its provisional prompt preview while
 * waiting for its coding agent to generate a native title.
 */
export function isThreadTitlePending(
  session: Pick<AgentChatSession, "cli_title" | "title_pending" | "running" | "message_count"> | null | undefined,
): boolean {
  if (!session) return false;
  if (session.cli_title?.trim()) return false;
  if (session.message_count > 1) return false;
  if (typeof session.title_pending === "boolean") return session.title_pending;
  return Boolean(session.running && session.message_count === 1);
}

const GITHUB_ITEM = /\bhttps?:\/\/(?:www\.)?github\.com\/[\w.-]+\/[\w.-]+\/(issues|pull)\/(\d+)\S*/gi;
const ANY_URL = /\bhttps?:\/\/(?:www\.)?([^\s/]+)\S*/gi;

/**
 * A title short enough to read in a narrow list. A thread's first message
 * often opens with a pasted link; a GitHub issue or pull request link becomes
 * "Issue #12" / "PR #12", any other link its host name.
 */
export function compactTitle(text: string): string {
  const out = text
    .replace(GITHUB_ITEM, (_match, kind: string, number: string) => `${kind.toLowerCase() === "pull" ? "PR" : "Issue"} #${number}`)
    .replace(ANY_URL, (_match, host: string) => host)
    .replace(/\s+/g, " ")
    .trim();
  return out;
}

/** Folders that hold linked git worktrees: the IDE's own and Claude Code's. */
const WORKTREE_FOLDERS = new Set([".worktrees", "worktrees"]);

/**
 * The worktree a thread works in, when its folder is one inside the project
 * (`<project>/.worktrees/<name>`, `<project>/.claude/worktrees/<name>`);
 * null when it works in the project's own checkout.
 */
export function threadWorktree(cwd: string, projectPath: string): string | null {
  if (!cwd || !projectPath || !isInside(cwd, projectPath)) return null;
  const base = comparablePath(projectPath);
  const rest = comparablePath(cwd).slice(base.length).split("/").filter(Boolean);
  const at = rest.findIndex((part) => WORKTREE_FOLDERS.has(part));
  if (at < 0 || at + 1 >= rest.length) return null;
  // The name as written, not case-folded.
  const written = cwd.replace(/\\/g, "/").split("/").filter(Boolean);
  return written[written.length - (rest.length - at - 1)] ?? rest[at + 1];
}

/** A path in one comparable spelling: forward slashes, no trailing slash, case folded on drive paths. */
export function comparablePath(path: string): string {
  let text = path.trim().replace(/\\/g, "/");
  while (text.length > 1 && text.endsWith("/") && !/^[A-Za-z]:\/$/.test(text)) text = text.slice(0, -1);
  // Windows paths are case-insensitive; POSIX paths are not and stay as written.
  return /^[A-Za-z]:\//.test(text) || text.startsWith("//") ? text.toLowerCase() : text;
}

/** True when `child` is `parent` or lies inside it. */
export function isInside(child: string, parent: string): boolean {
  const a = comparablePath(child);
  const b = comparablePath(parent);
  if (!a || !b) return false;
  return a === b || a.startsWith(b.endsWith("/") ? b : `${b}/`);
}

/**
 * The project a thread belongs to: the one it was started in when that is
 * remembered, else the deepest project folder holding the thread's folder.
 */
export function projectIdFor(
  session: Pick<AgentChatSession, "session_id" | "cwd">,
  projects: readonly IdeProject[],
  projectOf: Readonly<Record<string, string>>,
): string | null {
  const remembered = projectOf[session.session_id];
  if (remembered && projects.some((project) => project.id === remembered)) return remembered;
  let best: IdeProject | null = null;
  for (const project of projects) {
    if (!project.path || !isInside(session.cwd, project.path)) continue;
    if (!best || comparablePath(project.path).length > comparablePath(best.path).length) best = project;
  }
  return best?.id ?? null;
}

/**
 * The moment a thread row is ordered by: the last message that reached it.
 * Tool calls and answers of a working thread leave it alone, so threads that
 * run side by side keep their places; `updated_ms` is the fallback for a
 * backend without the field.
 */
export function threadOrderMs(session: Pick<AgentChatSession, "updated_ms" | "last_message_ms">): number {
  return session.last_message_ms || session.updated_ms;
}

/** Every project's threads, most recently prompted first; a manual order holds until a thread is prompted again. */
export function threadsByProject(
  sessions: readonly AgentChatSession[],
  projects: readonly IdeProject[],
  projectOf: Readonly<Record<string, string>>,
  threadOrder: Readonly<Record<string, readonly string[]>> = {},
  threadOrderAt: Readonly<Record<string, number>> = {},
): Map<string, AgentChatSession[]> {
  const out = new Map<string, AgentChatSession[]>();
  for (const session of sessions) {
    const projectId = projectIdFor(session, projects, projectOf);
    if (!projectId) continue;
    const list = out.get(projectId);
    if (list) list.push(session);
    else out.set(projectId, [session]);
  }
  for (const [projectId, list] of out) {
    // New threads — and any existing thread prompted after the manual order was
    // saved — enter above the saved ones in most-recently-prompted order.
    const rank = new Map(threadOrder[projectId]?.map((id, index) => [id, index]));
    const cutoff = threadOrderAt[projectId] ?? 0;
    const rankOf = (session: AgentChatSession) => {
      const saved = rank.get(session.session_id);
      if (saved === undefined) return -1;
      return threadOrderMs(session) > cutoff ? -1 : saved;
    };
    list.sort((a, b) => rankOf(a) - rankOf(b) || threadOrderMs(b) - threadOrderMs(a));
  }
  return out;
}

/**
 * The row's state: what the agent needs from the person first (an open
 * question, then an approval), then work, then news since the last look.
 */
export function threadStatus(
  session: Pick<AgentChatSession, "session_id" | "running" | "pending_approvals" | "pending_questions" | "needs" | "updated_ms">,
  seen: Readonly<Record<string, number>>,
  openSessionId: string | null,
): ThreadStatus {
  if ((session.pending_questions && session.pending_questions.length > 0) || session.needs === "question") return "question";
  if (session.pending_approvals && session.pending_approvals.length > 0) return "approval";
  if (session.running) return "running";
  if (session.session_id !== openSessionId && session.updated_ms > (seen[session.session_id] ?? Number.POSITIVE_INFINITY)) {
    return "unseen";
  }
  return "idle";
}

/**
 * Everything a thread can be doing, told apart: `threadStatus` plus what the
 * thread list knows beyond "running" (`waiting_on`, `needs`). The Agents board
 * and the sidebar both read this, so a thread never says two things.
 *
 * `access`: a running turn waits for a sign-in or a key. `waiting`: it waits
 * for background tasks or one long command. `plan`: a plan waits for a
 * decision. `failed`: the last turn ended in an error. `reply`: the last
 * message ended in a question written in words. `resumes`: a usage limit
 * stopped it, and it goes on by itself at the reset.
 */
export type ThreadActivity = ThreadStatus | "access" | "waiting" | "plan" | "failed" | "reply" | "resumes";

type ActivitySession = Pick<AgentChatSession,
  "session_id" | "running" | "pending_approvals" | "pending_questions" | "needs" | "waiting_on" | "resumes_ms" | "updated_ms">;

export function threadActivity(
  session: ActivitySession,
  seen: Readonly<Record<string, number>>,
  openSessionId: string | null,
): ThreadActivity {
  const status = threadStatus(session, seen, openSessionId);
  if (status === "question" || status === "approval") return status;
  if (status === "running") {
    if (session.needs === "credential") return "access";
    return session.waiting_on && session.waiting_on.length > 0 ? "waiting" : "running";
  }
  if (session.needs === "reply" || session.needs === "plan" || session.needs === "failed") return session.needs;
  return session.resumes_ms ? "resumes" : status;
}

/** What a sidebar row shows: a word only where the thread waits for the person, else the spinner, the news dot or nothing. */
export type ThreadAsk = "question" | "approval" | "plan" | "access";
export type ThreadRowState = ThreadAsk | "running" | "unseen" | "idle";

/**
 * The state a sidebar row shows. The list says in words only what needs the
 * person. Everything else the board tells apart reads here as it always did:
 * a turn that waits for its own background tasks or a long command is work
 * (the spinner), and a failed turn or a message that ends in a question mark
 * is a thread at rest (the news dot, or nothing).
 */
export function threadRowState(
  session: ActivitySession,
  seen: Readonly<Record<string, number>>,
  openSessionId: string | null,
): ThreadRowState {
  const activity = threadActivity(session, seen, openSessionId);
  if (activity === "waiting") return "running";
  if (activity === "failed" || activity === "reply" || activity === "resumes") return threadStatus(session, seen, openSessionId);
  return activity;
}

/**
 * The states in which a thread cannot go on without the person, the most
 * pressing first. Their labels stay on screen whatever the pointer does.
 */
export const THREAD_ASKS: readonly ThreadAsk[] = ["question", "approval", "plan", "access"];

/** Whether a row's thread waits for the person. */
export function asksPerson(state: ThreadRowState): state is ThreadAsk {
  return (THREAD_ASKS as readonly ThreadRowState[]).includes(state);
}

/** Coding agents and selectable model harnesses, connected ones first. */
export function threadAgents(options: readonly ProviderOption[]): ProviderOption[] {
  return options
    .filter((option) => Boolean(option.agent || option.harness))
    .sort((a, b) => Number(b.connected) - Number(a.connected));
}

/** Prefer the catalog default, keeping an unavailable choice visible if none are installed. */
export function defaultHarness(options: readonly ProviderOption[], source: string): ProviderOption | undefined {
  const choices = options.filter((row) => row.model_source_id === source && row.harness_agent);
  return choices.find((row) => row.default_harness && row.connected)
    ?? choices.find((row) => row.connected) ?? choices[0];
}

/** "now", "5m", "3h", "2d", "4w" — how long ago, the way a dense list says it. */
export function shortAge(ms: number, now = Date.now()): string {
  const seconds = Math.max(0, Math.round((now - ms) / 1000));
  if (seconds < 60) return translate("ide_threads.age_now");
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return fill(translate("ide_threads.age_minutes"), { count: minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return fill(translate("ide_threads.age_hours"), { count: hours });
  const days = Math.floor(hours / 24);
  if (days < 7) return fill(translate("ide_threads.age_days"), { count: days });
  return fill(translate("ide_threads.age_weeks"), { count: Math.floor(days / 7) });
}

/** Midnight, local time, of the day a moment falls on. */
function dayStart(ms: number): number {
  const day = new Date(ms);
  day.setHours(0, 0, 0, 0);
  return day.getTime();
}

/** Whole calendar days between two moments; rounding absorbs a daylight-saving hour. */
function daysApart(laterMs: number, earlierMs: number): number {
  return Math.round((dayStart(laterMs) - dayStart(earlierMs)) / 86_400_000);
}

/**
 * The day a thread row opens in a list sorted by last activity: "Yesterday",
 * then "Mon, 9 Nov". Null while the row shares its day with the row above, and
 * for today's rows at the top of the list, which need no heading.
 *
 * The day is the one of the thread's last message (`threadOrderMs`), the same
 * moment the list is sorted by: a thread started on Monday and written to
 * again on Wednesday stands under Wednesday.
 */
export function threadDayBreak(activityMs: number, aboveMs: number | null, locale: string, now = Date.now()): string | null {
  const age = daysApart(now, activityMs);
  if (aboveMs === null ? age <= 0 : daysApart(aboveMs, activityMs) === 0) return null;
  let label: string;
  if (age <= 1) {
    label = new Intl.RelativeTimeFormat(locale, { numeric: "auto" }).format(-Math.max(age, 0), "day");
  } else {
    const sameYear = new Date(activityMs).getFullYear() === new Date(now).getFullYear();
    label = new Date(activityMs).toLocaleDateString(locale, {
      weekday: "short", day: "numeric", month: "short", ...(sameYear ? {} : { year: "numeric" }),
    });
  }
  return label.charAt(0).toLocaleUpperCase(locale) + label.slice(1);
}

/** The last folder name of a path — what a branch-less checkout is called. */
export function folderLabel(path: string): string {
  const parts = path.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] ?? path;
}

/** The agent, model, effort and access the person picked last — what every new thread starts on. */
export interface ThreadSeat {
  provider: string;
  model: string;
  effort: string;
  /** The coding CLI's speed tier (fast mode); empty or absent = standard. */
  speed?: string;
  permissionMode: string;
}

const SEAT_KEY = "jarvis.ide.threadSeat.v1";

/** Remember an explicit pick. Opening an old thread never calls this, so it never moves the seat. */
export function rememberSeat(seat: ThreadSeat): void {
  if (!seat.provider) return;
  try {
    localStorage.setItem(SEAT_KEY, JSON.stringify({
      provider: seat.provider, model: seat.model, effort: seat.effort, speed: seat.speed ?? "", permissionMode: seat.permissionMode,
    }));
  } catch { /* storage blocked: new threads start on the provider's defaults */ }
}

export function rememberedSeat(): ThreadSeat | null {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(SEAT_KEY) ?? "null");
    if (!raw || typeof raw !== "object") return null;
    const row = raw as Record<string, unknown>;
    if (typeof row.provider !== "string" || !row.provider) return null;
    const text = (value: unknown) => (typeof value === "string" ? value : "");
    return { provider: row.provider, model: text(row.model), effort: text(row.effort), speed: text(row.speed), permissionMode: text(row.permissionMode) };
  } catch {
    return null;
  }
}

/**
 * Remember what the person picked in the open thread. The access mode of a thread an agent opened
 * is no pick of theirs, unless it is what they picked now.
 */
export function rememberPick({ activeSession, catalog, draft }: ReturnType<ThreadChatStore["getState"]>, picked: Partial<ThreadSeat>): void {
  if (!activeSession?.started_by || picked.permissionMode !== undefined) return rememberSeat(draft);
  const last = rememberedSeat();
  const usual = catalog?.providers.find((row) => row.id === draft.provider)?.default_permission_mode ?? "";
  rememberSeat({ ...draft, permissionMode: last?.provider === draft.provider ? last.permissionMode : usual });
}

/**
 * What a new thread starts on: the last pick, else the newest thread the person started, else
 * the agent at hand in its default access mode. A thread an agent opened stands in a mode nobody
 * picked here, so it lends a new one nothing of it.
 */
export function startingSeat({ catalog, sessions, draft }: ReturnType<ThreadChatStore["getState"]>): ThreadSeat {
  const picked = rememberedSeat();
  if (picked) return picked;
  const rows = catalog?.providers ?? [];
  const cli = new Set(rows.filter((row) => row.agent || row.harness).map((row) => row.id));
  const newest = sessions.filter((row) => cli.has(row.provider) && !row.started_by).sort((x, y) => y.created_ms - x.created_ms)[0];
  if (newest) return { provider: newest.provider, model: newest.model, effort: newest.effort, permissionMode: newest.permission_mode };
  const usual = rows.find((row) => row.id === draft.provider)?.default_permission_mode;
  return { provider: draft.provider, model: draft.model, effort: draft.effort, permissionMode: usual ?? "" };
}
