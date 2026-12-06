import { agentChatSocketUrl } from "@/lib/agentChatApi";
import { jitteredDelay, requestConnect } from "@/lib/connectBudget";
import { mintWsTicket } from "@/lib/ws";

export const MAX_WS_AUTH_RETRIES = 3;

export function tryOpenAgentChatSocket(
  sessionId: string,
  afterSeq: number,
  ticket?: string | null,
): WebSocket | null {
  try {
    return new WebSocket(agentChatSocketUrl(sessionId, afterSeq, ticket));
  } catch {
    return null;
  }
}

export interface AgentChatCloseOutcome {
  authRetries: number;
  reconnectAttempt: number;
  cancelReconnect: (() => void) | null;
}

export function handleAgentChatClose(
  ev: CloseEvent | undefined,
  opts: {
    authRetries: number;
    reconnectAttempt: number;
    baseMs: number;
    maxMs: number;
    onTicket: (ticket: string) => void;
    onReconnect: () => void;
  },
): AgentChatCloseOutcome {
  const code = typeof ev?.code === "number" ? ev.code : 0;
  if (code === 4403 || code === 4404) {
    return { authRetries: opts.authRetries, reconnectAttempt: opts.reconnectAttempt, cancelReconnect: null };
  }
  if (code === 4401) {
    if (opts.authRetries >= MAX_WS_AUTH_RETRIES) {
      return { authRetries: opts.authRetries, reconnectAttempt: opts.reconnectAttempt, cancelReconnect: null };
    }
    void mintWsTicket().then((ticket) => {
      if (ticket) opts.onTicket(ticket);
    });
    return { authRetries: opts.authRetries + 1, reconnectAttempt: opts.reconnectAttempt, cancelReconnect: null };
  }
  const nextAttempt = opts.reconnectAttempt + 1;
  const cancelReconnect = requestConnect(
    opts.onReconnect,
    jitteredDelay(nextAttempt - 1, opts.baseMs, opts.maxMs),
  );
  return { authRetries: opts.authRetries, reconnectAttempt: nextAttempt, cancelReconnect };
}
