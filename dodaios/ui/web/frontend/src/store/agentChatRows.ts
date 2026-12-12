import type { AgentChatSession } from "@/lib/agentChatApi";

/**
 * Fold a single-session payload (socket snapshot or PATCH reply) onto the
 * list's row without losing what only the list endpoint decorated.
 *
 * `GET /sessions` names coding threads through `cli_title` and the titler
 * (`title`), and attaches list metadata (`code`, `team_id`, …). A payload that
 * omits `cli_title` (an older backend's snapshot or PATCH) carries the raw
 * opening message as `title`; spreading that straight onto the row flickers the
 * sidebar title back to the raw message until the next poll restores it.
 */
export function mergeSessionRow(
  existing: AgentChatSession | undefined,
  incoming: AgentChatSession,
): AgentChatSession {
  if (!existing) return incoming;
  const merged: AgentChatSession = { ...existing, ...incoming };
  if (incoming.code === undefined && existing.code !== undefined) merged.code = existing.code;
  const cleared = Boolean(incoming.cleared_seq && incoming.cleared_seq > (existing.cleared_seq ?? 0));
  if (cleared) {
    if (incoming.cli_title === undefined) merged.cli_title = "";
    if (incoming.title_pending === undefined) merged.title_pending = false;
    return merged;
  }
  if (incoming.cli_title === undefined) {
    if (existing.title && incoming.title) merged.title = existing.title;
    if (existing.vendor_session && !incoming.vendor_session) merged.cli_title = "";
    else if (existing.cli_title !== undefined) merged.cli_title = existing.cli_title;
  }
  if (incoming.title_pending === undefined) {
    if (merged.cli_title?.trim()) merged.title_pending = false;
    else if (existing.title_pending !== undefined) merged.title_pending = existing.title_pending;
  }
  return merged;
}

/** Apply a live `session_updated` patch; an explicit rename or cleared CLI session drops stale `cli_title`. */
export function applySessionPatch(row: AgentChatSession, patch: Record<string, unknown>): AgentChatSession {
  const updated = { ...row, ...patch } as AgentChatSession;
  if (("title" in patch || patch.vendor_session === "") && patch.cli_title === undefined) {
    updated.cli_title = "";
    if (patch.title_pending === undefined) updated.title_pending = false;
  }
  if (typeof patch.cli_title === "string" && patch.cli_title.trim() && patch.title_pending === undefined) {
    updated.title_pending = false;
  }
  return updated;
}

/** True when a `session_updated` patch changed the session's shown title (`cli_title`, `title`, or `title_pending`). */
export function isTitlePatch(kind: string, patch: Record<string, unknown> | null): boolean {
  return kind === "session_updated" && Boolean(patch && ("cli_title" in patch || "title" in patch || "title_pending" in patch));
}
