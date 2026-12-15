import { EMPTY_TIMELINE, reduceEvents, type Timeline, type TurnBlock } from "@/components/agentchat/reduce";
import { agentChatSocketUrl, json, type AgentChatEvent, type AgentChatSession } from "@/lib/agentChatApi";

/** Null means the complete chat exceeds the read-ahead budget. */
export async function fetchAgentChatPreload(
  sessionId: string,
  options: { signal?: AbortSignal } = {},
): Promise<{ session: AgentChatSession; events: AgentChatEvent[] } | null> {
  const url = `/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/preload`;
  return json(await fetch(url, options), "session-failed");
}

interface Frame {
  type?: string;
  session?: AgentChatSession;
  events?: AgentChatEvent[];
  event?: AgentChatEvent;
}

/** A list refresh can learn about a clear before the socket or hover read.
 * The event at the boundary is the clear notice itself. */
export function reduceHistory(base: Timeline, events: AgentChatEvent[], clearedSeq = 0): Timeline {
  if (!clearedSeq) return reduceEvents(base, events);
  return reduceEvents(
    base.lastSeq < clearedSeq ? EMPTY_TIMELINE : base,
    events.filter((event) => event.seq >= clearedSeq),
  );
}

/** One private timeline per socket. Only the final snapshot publishes it.
 * A disconnect or a switch before that point discards the partial replay. */
export function chatHistory(sessionId: string, after: number) {
  const paged = after === 0;
  let pending = EMPTY_TIMELINE;
  return {
    url: agentChatSocketUrl(sessionId, after) + (paged ? "?pages=1&recent=1" : ""),
    read(data: string, clearedSeq = 0): { frame: Frame; history: Timeline } | null {
      const frame: Frame = JSON.parse(data);
      if (paged && frame.type === "history") {
        pending = reduceHistory(pending, frame.events ?? [], clearedSeq);
        return null;
      }
      const history = pending;
      if (frame.type === "snapshot") pending = EMPTY_TIMELINE;
      return { frame, history };
    },
  };
}

/** A projection may feed the view, never the outbox, approvals or resume cursor. */
export function visibleChatItems(state: {
  opening?: boolean;
  recent?: Timeline["items"];
  timeline: Timeline;
}) {
  return state.opening && state.recent && !state.timeline.items.length
    ? state.recent : state.timeline.items;
}

function outputLength(blocks: TurnBlock[]): number {
  let total = 0;
  for (const block of blocks) {
    if (block.kind === "tool") {
      total += block.output?.length ?? 0;
      if (block.subagent) total += outputLength(block.subagent.blocks);
    } else if (block.kind === "text" || block.kind === "reasoning") total += block.text.length;
  }
  return total;
}

/** One transcript can carry 120 MiB of tool output. Limit retained strings as
 * well as entry count. Eviction only costs a fresh read on the next visit. */
export class TimelineCache {
  private entries = new Map<string, { timeline: Timeline; length: number }>();
  private length = 0;
  constructor(private budget = 128 * 1024 * 1024) {}

  has(id: string) { return this.entries.has(id); }
  get(id: string) { return this.entries.get(id)?.timeline; }

  delete(id: string) {
    this.length -= this.entries.get(id)?.length ?? 0;
    this.entries.delete(id);
  }

  remember(id: string, timeline: Timeline) {
    if (timeline.lastSeq <= 0 && !timeline.items.length) return;
    this.delete(id);
    let length = 0;
    for (const item of timeline.items) {
      if (item.type === "turn") length += outputLength(item.blocks);
      if (item.type === "user") length += item.text.length;
    }
    if (length > this.budget) return;
    this.entries.set(id, { timeline, length });
    this.length += length;
    while (this.entries.size > 24 || this.length > this.budget) {
      const oldest = this.entries.keys().next().value;
      if (oldest === undefined) break;
      this.delete(oldest);
    }
  }
}
