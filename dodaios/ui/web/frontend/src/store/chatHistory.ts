import { EMPTY_TIMELINE, reduceEvents, type Timeline } from "@/components/agentchat/reduce";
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

/** One private timeline per socket. Only the final snapshot publishes it.
 * A disconnect or a switch before that point discards the partial replay. */
export function chatHistory(sessionId: string, after: number, coding: boolean) {
  const paged = coding && after === 0;
  let pending = EMPTY_TIMELINE;
  return {
    url: agentChatSocketUrl(sessionId, after) + (paged ? "?pages=1" : ""),
    read(data: string): { frame: Frame; history: Timeline } | null {
      const frame: Frame = JSON.parse(data);
      if (paged && frame.type === "history") {
        pending = reduceEvents(pending, frame.events ?? []);
        return null;
      }
      const history = pending;
      if (frame.type === "snapshot") pending = EMPTY_TIMELINE;
      return { frame, history };
    },
  };
}
