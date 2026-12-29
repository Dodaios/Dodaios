import { json, type AgentChatSession } from "./agentChatApi";

/** Live status of a coding thread shown on inline thread chips. */
export type ThreadLinkState = "starting" | "busy" | "idle" | "needs_input" | "needs_attention";

/** The coding thread a chat link names (`GET /thread-links/{ref}`). */
export interface ThreadLinkInfo {
  /** False when no thread answers to the reference (any more). */
  found: boolean;
  session_id?: string;
  code?: string;
  /** The thread's name as the IDE's sidebar shows it. */
  title?: string;
  /** The coding CLI's registry id (`claude`, `codex`, …); "" when it has none. */
  agent?: string;
  /** The coding agent's own name ("Claude Code"). */
  agent_label?: string;
  /** The thread's provider id: names the logo of a thread that runs on an API model. */
  provider?: string;
  running?: boolean;
  /** Current thread state when reported by the backend. */
  state?: ThreadLinkState;
  /** The name of the access mode it runs in, as its permission pill shows it. */
  access?: string;
  needs?: AgentChatSession["needs"];
  outcome?: string;
  pending_approvals?: string[];
  pending_questions?: string[];
}

/** Title, coding agent, and current state of the thread a session id or code names. */
export async function fetchThreadLink(ref: string): Promise<ThreadLinkInfo> {
  return json<ThreadLinkInfo>(
    await fetch(`/api/agent-chat/thread-links/${encodeURIComponent(ref)}`),
    "thread-link-failed",
  );
}
