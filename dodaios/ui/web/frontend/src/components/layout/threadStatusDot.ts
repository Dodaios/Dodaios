/**
 * Sidebar and thread status indicator helper:
 * - Orange dot (pulsing) when a turn is actively running.
 * - Green dot when a reply finished while unread / off-screen.
 * - Null when idle.
 */

export type ThreadDotKind = "running" | "unread" | "idle";

export interface ThreadStatusDotInfo {
  kind: Exclude<ThreadDotKind, "idle">;
  dotClass: string;
  labelKey: string;
  pulse: boolean;
}

export interface ThreadDotInput {
  running?: boolean;
  hasUnreadReply?: boolean;
}

/** Resolve the visual dot state for a chat or coding thread row. */
export function resolveThreadStatusDot(input: ThreadDotInput): ThreadStatusDotInfo | null {
  if (input.running) {
    return {
      kind: "running",
      dotClass: "bg-orange-500 animate-pulse",
      labelKey: "agent_chat.thread_dot_running",
      pulse: true,
    };
  }
  if (input.hasUnreadReply) {
    return {
      kind: "unread",
      dotClass: "bg-emerald-500",
      labelKey: "agent_chat.thread_dot_unread",
      pulse: false,
    };
  }
  return null;
}
