import type { AgentChatEvent, AgentChatSession } from "@/lib/agentChatApi";

/** True when a socket event represents a new prompt sent or queued for the thread. */
export function isPromptEvent(event: Pick<AgentChatEvent, "kind" | "payload">): boolean {
  return event.kind === "user_message"
    || event.kind === "agent_message"
    || (event.kind === "notice" && event.payload?.kind === "message_queued");
}

/** Advance a session row's prompt timestamps so the sidebar promotes it immediately. */
export function bumpSessionMessageMs(row: AgentChatSession, atMs: number): AgentChatSession {
  if (!atMs) return row;
  const last = Math.max(row.last_message_ms ?? 0, atMs);
  const updated = Math.max(row.updated_ms, atMs);
  if (last === (row.last_message_ms ?? 0) && updated === row.updated_ms) return row;
  return { ...row, last_message_ms: last, updated_ms: updated };
}

/** Update `activeSession` and `sessions` when a prompt is accepted for `sid`. */
export function patchPromptedSessions<S extends { activeSessionId: string | null; activeSession: AgentChatSession | null; sessions: AgentChatSession[] }>(
  state: S,
  sid: string,
  atMs: number,
  align: (row: AgentChatSession) => AgentChatSession,
): Partial<S> | S {
  const touch = (row: AgentChatSession) => {
    const bumped = bumpSessionMessageMs(row, atMs);
    return state.activeSessionId === sid ? align(bumped) : bumped;
  };
  const active = state.activeSession?.session_id === sid ? touch(state.activeSession) : state.activeSession;
  const sessions = state.sessions.map((row) => row.session_id === sid ? touch(row) : row);
  return active !== state.activeSession || sessions.some((row, i) => row !== state.sessions[i])
    ? ({ activeSession: active, sessions } as Partial<S>)
    : state;
}
