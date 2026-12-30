/**
 * Thread fork and "open a pane as a thread": loaded on use, so the startup
 * bundle does not carry them.
 */
import { invalidateAgentChatSessions, json, type AgentChatSession } from "@/lib/agentChatApi";

/** A thread that continues the conversation a grid pane is having. */
export async function threadFromTerminal(
  name: string,
  workspaceId?: string | null,
): Promise<AgentChatSession> {
  const session = await json<AgentChatSession>(
    await fetch("/api/agent-chat/sessions/from-terminal", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, workspace_id: workspaceId ?? null }),
    }),
    "create-failed",
  );
  invalidateAgentChatSessions();
  return session;
}

/** Copy a thread into a new one, optionally up to a completed turn or in a fresh git worktree. */
export async function forkAgentChatSession(
  sessionId: string,
  input: { worktree?: boolean; name?: string; title?: string; up_to_turn_id?: string } = {},
): Promise<AgentChatSession & { not_restored?: string[] }> {
  const session = await json<AgentChatSession & { not_restored?: string[] }>(
    await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/fork`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input),
    }),
    "fork-failed",
  );
  invalidateAgentChatSessions();
  return session;
}

export interface HandoverSessionInput {
  provider: string;
  model?: string;
  effort?: string | null;
  speed?: string;
  mode?: "in_place" | "new_thread";
  worktree?: boolean;
  name?: string;
  title?: string;
  prompt?: string;
  send_now?: boolean;
}

export interface HandoverSessionResult extends AgentChatSession {
  turn_id?: string;
  source_session_id?: string;
}

/** Hand a coding thread's context over to another agent/model or a fresh session. */
export async function handoverAgentChatSession(
  sessionId: string,
  input: HandoverSessionInput,
): Promise<HandoverSessionResult> {
  const session = await json<HandoverSessionResult>(
    await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/handover`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input),
    }),
    "handover-failed",
  );
  invalidateAgentChatSessions();
  return session;
}
