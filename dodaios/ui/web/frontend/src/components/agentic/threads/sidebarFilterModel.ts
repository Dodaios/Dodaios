import type { AgentChatSession } from "@/lib/agentChatApi";
import type { TeamThreadRow } from "@/lib/teamThreadsApi";
import type { SidebarFilterSnapshot, SidebarStateFilter } from "@/store/sidebarFilters";
import type { ThreadFlagKind } from "@/store/threadFlags";
import { asksPerson, threadActivity, threadOrderMs, threadRowState } from "./threadModel";

/** Matches `RECENT_S = 24 * 3600` in `dodaios/agentic_ide/chat_threads.py`. */
export const RECENT_ACTIVITY_WINDOW_MS = 24 * 60 * 60 * 1000;

export type FilterableSession = Pick<
  AgentChatSession,
  | "session_id"
  | "running"
  | "pending_approvals"
  | "pending_questions"
  | "needs"
  | "waiting_on"
  | "resumes_ms"
  | "updated_ms"
  | "last_message_ms"
>;

export type FilterableTeam = Pick<TeamThreadRow, "team_id" | "state" | "updated_ms">;

export interface SidebarFilterCounts {
  total: number;
  states: Record<SidebarStateFilter, number>;
  anyFlag: number;
  flags: Record<ThreadFlagKind, number>;
}

/** Whether a single session satisfies one high-value sidebar state filter. */
export function matchesStateFilter(
  session: FilterableSession,
  stateFilter: SidebarStateFilter,
  seen: Readonly<Record<string, number>>,
  openSessionId: string | null,
  nowMs: number,
): boolean {
  const activity = threadActivity(session, seen, openSessionId);
  const rowState = threadRowState(session, seen, openSessionId);

  switch (stateFilter) {
    case "in_progress":
      return activity === "running" || activity === "waiting";
    case "waiting_on_you":
      return asksPerson(rowState) || activity === "reply";
    case "attention":
      return (
        asksPerson(rowState) ||
        activity === "reply" ||
        activity === "failed" ||
        activity === "resumes" ||
        rowState === "unseen"
      );
    case "recent": {
      const latestMs = Math.max(session.updated_ms || 0, threadOrderMs(session) || 0);
      return latestMs > 0 && nowMs - latestMs <= RECENT_ACTIVITY_WINDOW_MS;
    }
  }
}

/** Whether a team thread satisfies one sidebar state filter. */
export function matchesTeamStateFilter(
  team: FilterableTeam,
  stateFilter: SidebarStateFilter,
  nowMs: number,
): boolean {
  switch (stateFilter) {
    case "in_progress":
      return team.state === "running";
    case "waiting_on_you":
    case "attention":
      return team.state === "needs_input";
    case "recent":
      return team.updated_ms > 0 && nowMs - team.updated_ms <= RECENT_ACTIVITY_WINDOW_MS;
  }
}

/** Whether a session's flag matches the active flag selection. */
export function matchesFlagFilter(
  flagKind: ThreadFlagKind | undefined,
  selection: SidebarFilterSnapshot["flags"],
): boolean {
  if (selection === "none") return true;
  if (!flagKind) return false;
  if (selection === "any") return true;
  return selection.includes(flagKind);
}

/**
 * Evaluate the full sidebar filter for one coding/chat thread:
 * OR within `states`, OR within `flags`, AND between `states` and `flags`.
 */
export function matchesSidebarFilter(
  session: FilterableSession,
  filter: SidebarFilterSnapshot,
  flagsMap: Readonly<Record<string, ThreadFlagKind>>,
  seen: Readonly<Record<string, number>>,
  openSessionId: string | null,
  nowMs: number,
): boolean {
  if (
    filter.states.length > 0 &&
    !filter.states.some((state) => matchesStateFilter(session, state, seen, openSessionId, nowMs))
  ) {
    return false;
  }
  return matchesFlagFilter(flagsMap[session.session_id], filter.flags);
}

/**
 * Evaluate the full sidebar filter for a team thread. Team threads do not carry
 * thread flags, so any active flag filter excludes them.
 */
export function matchesTeamSidebarFilter(
  team: FilterableTeam,
  filter: SidebarFilterSnapshot,
  nowMs: number,
): boolean {
  if (filter.flags !== "none") return false;
  if (filter.states.length === 0) return true;
  return filter.states.some((state) => matchesTeamStateFilter(team, state, nowMs));
}

/**
 * Single-pass O(N) counter for every filter option shown in the filter popover.
 */
export function countSidebarFilters(
  sessions: readonly FilterableSession[],
  teams: readonly FilterableTeam[],
  flagsMap: Readonly<Record<string, ThreadFlagKind>>,
  seen: Readonly<Record<string, number>>,
  openSessionId: string | null,
  nowMs: number,
): SidebarFilterCounts {
  const counts: SidebarFilterCounts = {
    total: sessions.length + teams.length,
    states: {
      in_progress: 0,
      waiting_on_you: 0,
      attention: 0,
      recent: 0,
    },
    anyFlag: 0,
    flags: {
      red: 0,
      orange: 0,
      blue: 0,
    },
  };

  for (const session of sessions) {
    if (matchesStateFilter(session, "in_progress", seen, openSessionId, nowMs)) {
      counts.states.in_progress += 1;
    }
    if (matchesStateFilter(session, "waiting_on_you", seen, openSessionId, nowMs)) {
      counts.states.waiting_on_you += 1;
    }
    if (matchesStateFilter(session, "attention", seen, openSessionId, nowMs)) {
      counts.states.attention += 1;
    }
    if (matchesStateFilter(session, "recent", seen, openSessionId, nowMs)) {
      counts.states.recent += 1;
    }
    const kind = flagsMap[session.session_id];
    if (kind) {
      counts.anyFlag += 1;
      counts.flags[kind] += 1;
    }
  }

  for (const team of teams) {
    if (matchesTeamStateFilter(team, "in_progress", nowMs)) counts.states.in_progress += 1;
    if (matchesTeamStateFilter(team, "waiting_on_you", nowMs)) counts.states.waiting_on_you += 1;
    if (matchesTeamStateFilter(team, "attention", nowMs)) counts.states.attention += 1;
    if (matchesTeamStateFilter(team, "recent", nowMs)) counts.states.recent += 1;
  }

  return counts;
}
