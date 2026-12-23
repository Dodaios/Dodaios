/**
 * The work a turn's agent started beside itself: background shells, agents it
 * sent to the background and other tasks its CLI keeps running.
 *
 * Two events carry it. `background_tasks` lists what runs right now, also
 * while the agent still writes. `background_wait` names what an agent that
 * ended its message waits for (its own tasks, or the agents a held turn sent
 * out). A runner whose CLI names no background work sends neither.
 */

import type { TimelineItem, TurnItem } from "./reduce";

export type BackgroundTaskKind = "shell" | "monitor" | "agent" | "task";

export interface BackgroundTask {
  id: string;
  /** What it does, in the agent's own words (a command's description, an agent's task). */
  text: string;
  kind: BackgroundTaskKind;
  /** The spawning call of a background agent: what opens its conversation. */
  agentId?: string;
  callId?: string;
  canStop?: boolean;
  status?: "paused" | "queued" | "waiting";
  waitingFor?: string;
  output?: string;
  stderr?: string;
  truncated?: boolean;
  progress?: number;
  lastMs?: number;
  pid?: number;
  /** When it was first named (epoch ms); 0 when unknown. */
  sinceMs: number;
}

const KINDS: ReadonlySet<string> = new Set(["shell", "monitor", "agent", "task"]);

function taskDetails(row: Record<string, unknown>, ms: number, before?: BackgroundTask) {
  const output = typeof row.output === "string" ? row.output : before?.output;
  const stderr = typeof row.stderr === "string" ? row.stderr : before?.stderr;
  const progress = typeof row.progress === "number" && row.progress >= 0 && row.progress <= 100
    ? row.progress : before?.progress;
  const changed = before?.output !== output || before?.stderr !== stderr || before?.progress !== progress;
  const lastMs = changed ? ms : before?.lastMs;
  return {
    ...(output ? { output: output.slice(-16384) } : {}),
    ...(stderr ? { stderr: stderr.slice(-16384) } : {}),
    ...(progress !== undefined ? { progress } : {}),
    ...(row.truncated === true || before?.truncated || (output?.length ?? 0) > 16384 || (stderr?.length ?? 0) > 16384 ? { truncated: true } : {}),
    ...(lastMs ? { lastMs } : {}),
  };
}

/** The list a `background_tasks` event carries; a task named before keeps its start. */
export function backgroundTasksFrom(raw: unknown, tsMs: number, before: readonly BackgroundTask[] = []): BackgroundTask[] {
  if (!Array.isArray(raw)) return [];
  const known = new Map(before.map((task) => [task.id, task]));
  const out: BackgroundTask[] = [];
  const seen = new Set<string>();
  for (const row of raw) {
    if (!row || typeof row !== "object") continue;
    const { id, text, kind, pid, status, waiting_for: waitingFor, can_stop: canStop, call_id: callId, agent_id: agentId } = row as Record<string, unknown>;
    if (typeof id !== "string" || !id || typeof text !== "string" || !text.trim()) continue;
    if (seen.has(id)) continue;
    seen.add(id);
    out.push({
      id, text: text.trim(), kind: typeof kind === "string" && KINDS.has(kind) ? kind as BackgroundTaskKind : "task",
      ...(typeof agentId === "string" && agentId ? { agentId } : {}),
      ...(typeof callId === "string" && callId ? { callId } : {}),
      ...(typeof pid === "number" && Number.isSafeInteger(pid) && pid > 0 ? { pid } : {}),
      ...(canStop === true ? { canStop: true } : {}),
      ...(status === "paused" || status === "queued" || status === "waiting" ? { status } : {}),
      ...(typeof waitingFor === "string" && waitingFor.trim() ? { waitingFor } : {}),
      ...taskDetails(row as Record<string, unknown>, tsMs, known.get(id)),
      sinceMs: known.get(id)?.sinceMs ?? tsMs,
    });
  }
  return out;
}

export interface WaitingAgent {
  id: string;
  name: string;
}

export function waitingAgentsFrom(raw: unknown): WaitingAgent[] | undefined {
  if (!Array.isArray(raw)) return undefined;
  const out: WaitingAgent[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") continue;
    const rec = entry as Record<string, unknown>;
    const id = typeof rec.id === "string" ? rec.id.trim() : "";
    const name = typeof rec.name === "string" ? rec.name.trim() : "";
    if (id || name) out.push({ id: id || `name:${name}`, name: name || id });
  }
  return out;
}

/**
 * Reconcile replayed timeline turns against the backend's authoritative live
 * parked-wait map (`session.parked_waiting`) and running state.
 *
 * Historical finished turns whose `turn_finished` recorded `background`
 * agents before parked waits emitted clearing `background_wait: []` events
 * (or whose waits settled/expired across restarts) are stripped so they
 * never leak into the live "Waiting for agents (N)" indicator.
 */
export function reconcileParkedWaiting<T extends { items: TimelineItem[] }>(
  timeline: T,
  parkedWaiting: Readonly<Record<string, readonly { id: string; name: string }[]>> | undefined,
  sessionRunning?: boolean,
): T {
  if (parkedWaiting === undefined && sessionRunning !== false) return timeline;
  let changed = false;
  const items = timeline.items.map((item) => {
    if (item.type !== "turn") return item;
    if (item.status === "running") {
      if (
        sessionRunning === false &&
        ((item.waitingOn?.length ?? 0) > 0 || (item.waitingAgents?.length ?? 0) > 0)
      ) {
        changed = true;
        return { ...item, waitingOn: undefined, waitingAgents: undefined };
      }
      return item;
    }
    if (parkedWaiting === undefined) return item;
    const live = waitingAgentsFrom(parkedWaiting[item.id]);
    if (live && live.length > 0) {
      changed = true;
      return { ...item, background: live.map((a) => a.name), backgroundAgents: live };
    }
    if ((item.background?.length ?? 0) > 0 || (item.backgroundAgents?.length ?? 0) > 0) {
      changed = true;
      return { ...item, background: undefined, backgroundAgents: undefined };
    }
    return item;
  });
  return changed ? { ...timeline, items } : timeline;
}

/**
 * The turn is open but nobody is writing: it has said what it had to say and
 * only waits for work it started elsewhere (background tasks, agents it sent
 * out). Such a turn is not the assistant typing.
 */
export function waitsInBackground(turn: Pick<TurnItem, "status" | "waitingOn">): boolean {
  return turn.status === "running" && (turn.waitingOn?.length ?? 0) > 0;
}

/**
 * What runs beside the thread's agent right now: the running turn's own
 * tasks, then whatever else it waits for by name only. Nothing once the turn
 * is over: its CLI ended, and with it everything it ran.
 */
export function runningBackgroundTasks(items: readonly TimelineItem[]): BackgroundTask[] {
  let turn: TurnItem | null = null;
  for (let index = items.length - 1; index >= 0 && !turn; index -= 1) {
    const item = items[index];
    if (item.type === "turn") turn = item;
  }
  if (!turn || turn.status !== "running") return [];
  const tasks = [...(turn.backgroundTasks ?? [])];
  const named = new Set(tasks.map((task) => task.text));
  (turn.waitingOn ?? []).forEach((text, index) => {
    if (named.has(text)) return;
    named.add(text);
    tasks.push({ id: `wait:${index}:${text}`, text, kind: "task", sinceMs: 0 });
  });
  return tasks;
}

export interface ActivityState {
  backgroundTasks?: BackgroundTask[];
  previousTasks?: TerminalTask[];
  taskSeq?: number;
}

export interface TerminalTask extends Omit<BackgroundTask, "status"> {
  endedMs: number;
  status: "finished" | "cancelled" | "failed" | "timeout" | "unknown";
  exitCode?: number;
}

/** A launch receipt is not a completion. Only a terminal event proves an outcome. */
export function taskSnapshot<T extends ActivityState>(state: T, raw: unknown, ended: unknown, ms: number, seq: number): T {
  if (!Array.isArray(raw) || (seq > 0 && seq <= (state.taskSeq ?? 0))) return state;
  const backgroundTasks = backgroundTasksFrom(raw, ms, state.backgroundTasks);
  const current = new Set(backgroundTasks.map(task => task.id));
  const outcomes = new Map((Array.isArray(ended) ? ended : []).filter(row => typeof row?.id === "string").map(row => [row.id, row]));
  const previousTasks = (state.previousTasks ?? []).filter(task => !current.has(task.id));
  for (const task of state.backgroundTasks ?? []) {
    if (current.has(task.id)) continue;
    const end = outcomes.get(task.id);
    previousTasks.push({ ...task, ...taskDetails(end ?? {}, ms, task), endedMs: ms, waitingFor: undefined,
      status: ["finished", "failed", "cancelled", "timeout"].includes(end?.status) ? end.status : "unknown",
      ...(Number.isInteger(end?.exit_code) ? { exitCode: end.exit_code } : {}),
    });
  }
  return { ...state, backgroundTasks, previousTasks, taskSeq: seq || state.taskSeq };
}

export interface ToolPreview {
  liveOutput?: string;
  stderr?: string;
  truncated?: boolean;
  activityStatus?: "timeout" | "cancelled" | "paused" | "queued" | "waiting";
  outputMs?: number;
  progress?: number;
  pid?: number;
  cwd?: string;
  exitCode?: number;
}

export function resultPreview(p: Record<string, unknown>, before?: ToolPreview | null): ToolPreview {
  const err = typeof p.stderr === "string" ? p.stderr : before?.stderr;
  return {
    ...(before?.liveOutput ? { liveOutput: before.liveOutput, outputMs: before.outputMs } : {}),
    ...(before?.cwd ? { cwd: before.cwd } : {}),
    ...(before?.pid ? { pid: before.pid } : {}),
    ...(typeof p.exit_code === "number" && Number.isInteger(p.exit_code) ? { exitCode: p.exit_code } : {}),
    ...(p.status === "timeout" || p.status === "cancelled" ? { activityStatus: p.status } : {}),
    ...(err ? { stderr: err.slice(-16384) } : {}),
    ...(p.truncated === true || (err && err.length > 16384) ? { truncated: true } : {}),
  };
}

/** An output snapshot can only update an open call and never creates one. */
export function toolPreview(turn: TurnItem, p: Record<string, unknown>, ms: number): TurnItem {
  if (turn.status !== "running") return turn;
  const index = turn.blocks.findIndex(b => b.kind === "tool" && b.callId === p.call_id);
  const block = turn.blocks[index];
  if (block?.kind !== "tool" || block.output !== null || (block.outputMs ?? 0) > ms) return turn;
  const blocks = turn.blocks.slice();
  blocks[index] = {
    ...block, outputMs: ms,
    activityStatus: p.status === "paused" || p.status === "queued" || p.status === "waiting"
      ? p.status : p.status === "running" ? undefined : block.activityStatus,
    truncated: p.truncated === true || (typeof p.output === "string" && p.output.length > 16384)
      || (typeof p.stderr === "string" && p.stderr.length > 16384) || block.truncated,
    ...(typeof p.stderr === "string" ? { stderr: p.stderr.slice(-16384) } : {}),
    ...(typeof p.output === "string" ? { liveOutput: p.output.slice(-16384) } : {}),
    ...(typeof p.progress === "number" && p.progress >= 0 && p.progress <= 100 ? { progress: p.progress } : {}),
    ...(typeof p.pid === "number" && Number.isSafeInteger(p.pid) && p.pid > 0 ? { pid: p.pid } : {}),
    ...(typeof p.cwd === "string" ? { cwd: p.cwd } : {}),
  };
  return { ...turn, blocks };
}
