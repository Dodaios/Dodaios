import { reduceEvent, type Timeline } from "@/components/agentchat/reduce";
import type { AgentChatEvent, AgentChatSession } from "@/lib/agentChatApi";

// Keep a short snapshot synchronous. While replaying a large one, return to
// the browser between slices so a pending input or paint can run. This must
// also progress in a covered window where animation frames can be suspended.
async function inSlices(
  events: AgentChatEvent[],
  active: () => boolean,
  visit: (event: AgentChatEvent) => void,
  complete?: () => void | Promise<void>,
): Promise<void> {
  let deadline = performance.now() + 4;
  for (let index = 0; index < events.length; ++index) {
    if (index && index % 16 === 0 && (index % 512 === 0 || performance.now() >= deadline)) {
      const scheduler = (globalThis as { scheduler?: { yield?: () => Promise<void> } }).scheduler;
      if (scheduler?.yield) await scheduler.yield();
      else await new Promise<void>((resume) => setTimeout(resume, 0));
      deadline = performance.now() + 4;
    }
    if (!active()) return;
    visit(events[index]);
  }
  if (active()) return complete?.();
}

/** Speculative reads stop folding once a socket snapshot wins the race. */
export async function replayPreload(base: Timeline, events: AgentChatEvent[], signal: AbortSignal): Promise<Timeline | null> {
  let timeline = base;
  await inSlices(events, () => !signal.aborted, (event) => { timeline = reduceEvent(timeline, event); });
  return signal.aborted ? null : timeline;
}

interface ChatFrame {
  type?: string;
  session?: AgentChatSession;
  events?: AgentChatEvent[];
  event?: AgentChatEvent;
}

/** One inbox per socket. No partial snapshot is observable. Subsequent
 * events stay in wire order and a superseded socket cannot publish them. */
export function chatInbox(
  current: () => boolean,
  baseForSnapshot: () => Timeline | null,
  publish: (session: AgentChatSession, timeline: Timeline, base: Timeline) => void,
  ingest: (event: AgentChatEvent) => void,
  reconnect: () => void,
) {
  let backlog: AgentChatEvent[] | null = null;
  return (data: string) => {
    let frame: ChatFrame;
    try {
      frame = JSON.parse(data);
    } catch {
      return; // A malformed frame cannot update the conversation.
    }
    if (frame.type === "event" && frame.event) {
      if (backlog) backlog.push(frame.event);
      else ingest(frame.event);
      return;
    }
    const session = frame.session;
    if (frame.type !== "snapshot" || !session) return;
    const base = baseForSnapshot();
    if (!base) return;
    let timeline = base;
    const queued: AgentChatEvent[] = [];
    backlog = queued;
    const active = () => current() && backlog === queued;
    void inSlices(frame.events ?? [], active, (event) => {
      timeline = reduceEvent(timeline, event);
    }, () => {
      publish(session, timeline, base);
      return inSlices(queued, active, ingest, () => { backlog = null; });
    }).catch((error: unknown) => {
      if (!active()) return;
      console.warn("Chat replay interrupted. Resuming from the last published event.", error);
      reconnect();
    });
  };
}
