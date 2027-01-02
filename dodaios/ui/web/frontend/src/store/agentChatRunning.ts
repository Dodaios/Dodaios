import type { AgentChatSession } from "@/lib/agentChatApi";
import { runningTurn, type Timeline, type TurnItem } from "@/components/agentchat/reduce";

/** Time allowed for a sent message's turn to appear in the timeline. */
export const TURN_START_GRACE_MS = 60_000;

function isRitualStart(item: Timeline["items"][number]): boolean {
  return item.type === "notice" && item.kind === "society_result"
    && item.data.source === "ritual" && item.data.late !== true;
}

/** Reconcile a session's reported state with its visible turn and latest send. */
export function runningForTimeline(
  timeline: Timeline,
  reported: boolean | undefined,
  opts: { now?: number; sentAtMs?: number } = {},
): boolean | undefined {
  if (runningTurn(timeline) !== null) return true;
  let lastTurn: TurnItem | null = null;
  let askedAt: number | null = null;
  let newestMessageSeen = false;
  let answeredByRitual = false;
  for (let i = timeline.items.length - 1; i >= 0; i -= 1) {
    const item = timeline.items[i];
    if (item.type === "turn") {
      lastTurn = item;
      break;
    }
    if (!newestMessageSeen && isRitualStart(item)) answeredByRitual = true;
    if (item.type === "user" && !newestMessageSeen) {
      newestMessageSeen = true;
      if (!answeredByRitual) askedAt = item.tsMs;
    }
  }
  const sent = opts.sentAtMs;
  if (sent !== undefined && (lastTurn === null || lastTurn.startedMs <= sent)) askedAt = Math.max(askedAt ?? 0, sent);
  if (askedAt !== null) {
    const now = opts.now ?? Date.now();
    return now - askedAt < TURN_START_GRACE_MS ? true : reported;
  }
  if (lastTurn) return false;
  return reported;
}

export function withRunning(session: AgentChatSession, timeline: Timeline, sentAtMs?: number): AgentChatSession {
  const running = runningForTimeline(timeline, session.running, { sentAtMs });
  return running === session.running ? session : { ...session, running };
}
