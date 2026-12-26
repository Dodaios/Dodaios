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

/** A list read started before a move must not roll the sidebar back. */
export function currentPlacementRow(active: AgentChatSession | null, listed: AgentChatSession): AgentChatSession {
  if (active?.session_id !== listed.session_id || listed.updated_ms >= active.updated_ms) return listed;
  return placementChanged(active, listed) ? active : listed;
}

function placementChanged(active: AgentChatSession, listed: AgentChatSession): boolean {
  return listed.computer_id !== undefined && (
    listed.computer_id !== (active.computer_id ?? "") ||
    (listed.pending_move ?? "") !== (active.pending_move ?? "") ||
    (listed.cloud_repo ?? "") !== (active.cloud_repo ?? "") ||
    (listed.cloud_branch ?? "") !== (active.cloud_branch ?? "")
  );
}

/**
 * Take the coding CLI's conversation id from a fresh list row onto the open
 * session. Nothing else tells the open session about it: no event carries the
 * id, and the open thread keeps its own object, so a new thread held the
 * `vendor_session: null` it was created with. The composer then announced a
 * fresh context handover after every first turn that would never happen.
 *
 * Only a row at least as new as the open session, on the same provider, is
 * taken: a list read in flight across a provider switch or a context reset
 * must not bring back the conversation that was left.
 */
export function adoptListedConversation(
  active: AgentChatSession,
  listed: AgentChatSession | undefined,
): AgentChatSession {
  if (!listed || listed.session_id !== active.session_id) return active;
  if (listed.provider !== active.provider) return active;
  if ((listed.cleared_seq ?? 0) < (active.cleared_seq ?? 0)) return active;
  if ((listed.updated_ms ?? 0) < (active.updated_ms ?? 0)) return active;
  // A move can finish in another window or after a turn while disconnected.
  // Its vendor id can legitimately be cleared when the conversation moves.
  if (placementChanged(active, listed)) {
    return {
      ...active, computer_id: listed.computer_id, pending_move: listed.pending_move ?? "",
      cloud_repo: listed.cloud_repo ?? "", cloud_branch: listed.cloud_branch ?? "",
      vendor_session: listed.vendor_session, updated_ms: listed.updated_ms,
    };
  }
  const vendor = listed.vendor_session || "";
  if (!vendor || vendor === active.vendor_session) return active;
  return { ...active, vendor_session: vendor };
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
