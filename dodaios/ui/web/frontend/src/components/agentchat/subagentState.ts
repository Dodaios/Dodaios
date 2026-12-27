import type { ActivityState } from "./backgroundWork";
import type { TurnBlock } from "./reduce";

/** How a sub-agent stands: still working, or how it ended. */
export type SubagentStatus = "running" | "done" | "failed" | "stopped";

/**
 * A sub-agent a coding agent spawned, filed on the call that spawned it. Its
 * own conversation — text, thoughts, calls, its own sub-agents — folds into
 * `blocks` from the events that name it (`agent_id`), never into the turn.
 */
export interface SubagentState extends ActivityState {
  waitingOn?: string[];
  /** The short task title ("Explore the auth code"). */
  description: string;
  /** The vendor's agent kind ("general-purpose", "Explore"); "" when it names none. */
  agentType: string;
  /** The model it runs on, as the CLI reports or the spawn call names it; "" when unknown. */
  model: string;
  /** The whole task the main agent gave it. */
  prompt: string;
  /** True when the model runtime encrypted the delegated prompt so no plain text exists locally. */
  promptEncrypted?: boolean;
  /** It runs beside the main agent; the spawn call's own result is only a receipt. */
  background: boolean;
  /** The vendor's thread id for the agent, when it has one (Codex, Antigravity, OpenCode, Grok, Kimi). */
  threadId: string;
  /** The CLI's task id (Claude Code / GLM workflows and background tasks). */
  taskId?: string;
  /** Workflow phase, Agent Team name, or /swarm title grouping many sub-agents. */
  group?: string;
  /** Workspace isolation mode (`worktree` | `share` | `branch`), when isolated. */
  isolation?: string;
  status: SubagentStatus;
  /** Its answer, as the vendor reported it at the end. */
  summary: string;
  /** What it is doing now ("Running the tests"). */
  activity: string;
  lastTool: string;
  tokens: number | null;
  toolUses: number | null;
  durationMs: number | null;
  startedMs: number;
  finishedMs: number | null;
  blocks: TurnBlock[];
}
