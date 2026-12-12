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

export type BackgroundTaskKind = "shell" | "agent" | "task";

export interface BackgroundTask {
  id: string;
  /** What it does, in the agent's own words (a command's description, an agent's task). */
  text: string;
  kind: BackgroundTaskKind;
  /** The spawning call of a background agent: what opens its conversation. */
  agentId?: string;
  /** When it was first named (epoch ms); 0 when unknown. */
  sinceMs: number;
}

const KINDS: ReadonlySet<string> = new Set(["shell", "agent", "task"]);

/** The list a `background_tasks` event carries; a task named before keeps its start. */
export function backgroundTasksFrom(raw: unknown, tsMs: number, before: readonly BackgroundTask[] = []): BackgroundTask[] {
  if (!Array.isArray(raw)) return [];
  const known = new Map(before.map((task) => [task.id, task.sinceMs]));
  const out: BackgroundTask[] = [];
  for (const row of raw) {
    if (!row || typeof row !== "object") continue;
    const { id, text, kind, agent_id: agentId } = row as Record<string, unknown>;
    if (typeof id !== "string" || !id || typeof text !== "string" || !text.trim()) continue;
    out.push({
      id, text: text.trim(), kind: typeof kind === "string" && KINDS.has(kind) ? kind as BackgroundTaskKind : "task",
      ...(typeof agentId === "string" && agentId ? { agentId } : {}),
      sinceMs: known.get(id) ?? tsMs,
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
    if (!named.has(text)) tasks.push({ id: `wait:${index}:${text}`, text, kind: "task", sinceMs: 0 });
  });
  return tasks;
}
