import { describe, expect, it } from "vitest";
import type { ThreadFlagKind } from "@/store/threadFlags";
import {
  RECENT_ACTIVITY_WINDOW_MS,
  countSidebarFilters,
  matchesSidebarFilter,
  matchesStateFilter,
  matchesTeamSidebarFilter,
  type FilterableSession,
  type FilterableTeam,
} from "./sidebarFilterModel";

const NOW = 1_800_000_000_000;

function makeSession(
  id: string,
  overrides: Partial<FilterableSession> = {},
): FilterableSession {
  return {
    session_id: id,
    running: false,
    pending_approvals: [],
    pending_questions: [],
    needs: "",
    waiting_on: [],
    resumes_ms: 0,
    updated_ms: NOW - 48 * 3600 * 1000,
    last_message_ms: NOW - 48 * 3600 * 1000,
    ...overrides,
  };
}

describe("sidebarFilterModel", () => {
  it("classifies every high-value state filter accurately", () => {
    const working = makeSession("s-work", { running: true });
    const bgWaiting = makeSession("s-bg", { running: true, waiting_on: ["pytest"] });
    const question = makeSession("s-q", { pending_questions: ["q1"] });
    const approval = makeSession("s-a", { pending_approvals: ["a1"] });
    const plan = makeSession("s-plan", { needs: "plan" });
    const access = makeSession("s-access", { running: true, needs: "credential" });
    const reply = makeSession("s-reply", { needs: "reply" });
    const failed = makeSession("s-fail", { needs: "failed" });
    const resumes = makeSession("s-res", { resumes_ms: NOW + 60_000 });
    const unseen = makeSession("s-unseen", { updated_ms: NOW - 30 * 3600 * 1000 });
    const recent = makeSession("s-recent", { updated_ms: NOW - 2 * 3600 * 1000 });
    const boundaryStale = makeSession("s-stale", {
      updated_ms: NOW - RECENT_ACTIVITY_WINDOW_MS - 1,
      last_message_ms: NOW - RECENT_ACTIVITY_WINDOW_MS - 1,
    });
    const seen = { "s-unseen": NOW - 35 * 3600 * 1000 };

    // In progress: working or waiting on own background tasks (not blocked on owner credential).
    expect(matchesStateFilter(working, "in_progress", seen, null, NOW)).toBe(true);
    expect(matchesStateFilter(bgWaiting, "in_progress", seen, null, NOW)).toBe(true);
    expect(matchesStateFilter(access, "in_progress", seen, null, NOW)).toBe(false);
    expect(matchesStateFilter(question, "in_progress", seen, null, NOW)).toBe(false);

    // Waiting on you: question, approval, plan, credential access, reply.
    for (const s of [question, approval, plan, access, reply]) {
      expect(matchesStateFilter(s, "waiting_on_you", seen, null, NOW), s.session_id).toBe(true);
    }
    expect(matchesStateFilter(working, "waiting_on_you", seen, null, NOW)).toBe(false);
    expect(matchesStateFilter(failed, "waiting_on_you", seen, null, NOW)).toBe(false);

    // Needs attention: waiting on you + failed + resumes + unseen.
    for (const s of [question, approval, plan, access, reply, failed, resumes, unseen]) {
      expect(matchesStateFilter(s, "attention", seen, null, NOW), s.session_id).toBe(true);
    }
    // Open session is not unseen.
    expect(matchesStateFilter(unseen, "attention", seen, "s-unseen", NOW)).toBe(false);
    expect(matchesStateFilter(working, "attention", seen, null, NOW)).toBe(false);

    // Recently active: within 24h window.
    expect(matchesStateFilter(recent, "recent", seen, null, NOW)).toBe(true);
    expect(matchesStateFilter(boundaryStale, "recent", seen, null, NOW)).toBe(false);
  });

  it("applies OR within states, OR within flags, and AND between states and flags", () => {
    const runningRed = makeSession("s1", { running: true });
    const waitingOrange = makeSession("s2", { pending_questions: ["q"] });
    const idleRed = makeSession("s3");
    const runningBlue = makeSession("s4", { running: true });
    const flags: Record<string, ThreadFlagKind> = {
      s1: "red",
      s2: "orange",
      s3: "red",
      s4: "blue",
    };

    // OR within states
    const stateOr = { states: ["in_progress", "waiting_on_you"] as const, flags: "none" as const };
    expect(matchesSidebarFilter(runningRed, stateOr, flags, {}, null, NOW)).toBe(true);
    expect(matchesSidebarFilter(waitingOrange, stateOr, flags, {}, null, NOW)).toBe(true);
    expect(matchesSidebarFilter(idleRed, stateOr, flags, {}, null, NOW)).toBe(false);

    // OR within flags
    const flagOr = { states: [] as const, flags: ["red", "orange"] as const };
    expect(matchesSidebarFilter(idleRed, flagOr, flags, {}, null, NOW)).toBe(true);
    expect(matchesSidebarFilter(waitingOrange, flagOr, flags, {}, null, NOW)).toBe(true);
    expect(matchesSidebarFilter(runningBlue, flagOr, flags, {}, null, NOW)).toBe(false);

    // AND across states and flags
    const combined = {
      states: ["in_progress", "waiting_on_you"] as const,
      flags: ["red"] as const,
    };
    expect(matchesSidebarFilter(runningRed, combined, flags, {}, null, NOW)).toBe(true);
    expect(matchesSidebarFilter(waitingOrange, combined, flags, {}, null, NOW)).toBe(false);
    expect(matchesSidebarFilter(idleRed, combined, flags, {}, null, NOW)).toBe(false);

    // Any flag
    const anyFlag = { states: ["in_progress"] as const, flags: "any" as const };
    expect(matchesSidebarFilter(runningBlue, anyFlag, flags, {}, null, NOW)).toBe(true);
    expect(matchesSidebarFilter(makeSession("s5", { running: true }), anyFlag, flags, {}, null, NOW)).toBe(false);
  });

  it("filters team threads by state and counts both sessions and teams in one pass", () => {
    const sessions = [
      makeSession("s1", { running: true, updated_ms: NOW - 10_000 }),
      makeSession("s2", { pending_approvals: ["a"], updated_ms: NOW - 10_000 }),
      makeSession("s3", { needs: "failed" }),
    ];
    const teams: FilterableTeam[] = [
      { team_id: "t1", state: "running", updated_ms: NOW - 5_000 },
      { team_id: "t2", state: "needs_input", updated_ms: NOW - 48 * 3600 * 1000 },
    ];
    const flags: Record<string, ThreadFlagKind> = { s1: "red", s3: "blue" };

    expect(matchesTeamSidebarFilter(teams[0], { states: ["in_progress"], flags: "none" }, NOW)).toBe(true);
    expect(matchesTeamSidebarFilter(teams[0], { states: ["in_progress"], flags: "any" }, NOW)).toBe(false);
    expect(matchesTeamSidebarFilter(teams[1], { states: ["waiting_on_you"], flags: "none" }, NOW)).toBe(true);

    const counts = countSidebarFilters(sessions, teams, flags, {}, null, NOW);
    expect(counts).toEqual({
      total: 5,
      states: {
        in_progress: 2,
        waiting_on_you: 2,
        attention: 3,
        recent: 3,
      },
      anyFlag: 2,
      flags: { red: 1, orange: 0, blue: 1 },
    });
  });
});
