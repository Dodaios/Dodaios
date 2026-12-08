import { describe, expect, it } from "vitest";
import type { SessionGitHubStatus } from "../useSessionGitHub";
import { pullRequestsOf } from "../threads/ThreadPullRequests";
import { BOARD_COLUMNS, MIN_COLUMN_PX, REST_MS, boardFit, boardVerdict, gitHubSettled, pullRequestStand, sortBoardItems, type BoardActivity } from "./agentBoard";

function github(overrides: Partial<SessionGitHubStatus> = {}): SessionGitHubStatus {
  return {
    repo: "owner/repo", branch: "feat/login", url: "https://github.com/owner/repo/pull/7",
    owned: true, published: true, available: true, reason: "", fetched_at: 1, state: "open", number: 7,
    ci_stale: false, merge_status: "blocked", review: "",
    ci: { state: "success", url: "", total: 1, passed: 1, failed: 0, pending: 0, running: 0, names: [], commit: "" },
    ...overrides,
  };
}

const ci = (state: SessionGitHubStatus["ci"]["state"]) => ({ ...github().ci, state });

const NOW = 10 * REST_MS;

function verdict(
  status: SessionGitHubStatus | null, activity: BoardActivity = "idle",
  { news = false, restedMs = 0 }: { news?: boolean; restedMs?: number } = {},
) {
  return boardVerdict({ activity, activityKey: `status.${activity}`, news, status, movedMs: NOW - restedMs }, NOW);
}

describe("boardVerdict", () => {
  const anyWork = [null, github(), github({ state: "merged" }), github({ merge_status: "clean" }), github({ ci: ci("failure") })];

  it("goes by what the agent does first, whatever its pull request says", () => {
    for (const status of anyWork) {
      expect(verdict(status, "working")).toMatchObject({ place: "building", label: "status.working", tone: "building", spin: true });
      expect(verdict(status, "waiting")).toMatchObject({ place: "waiting", label: "status.waiting", tone: "waiting", spin: false });
      expect(verdict(status, "attention")).toMatchObject({ place: "needs", label: "status.attention", tone: "needs" });
      expect(verdict(status, "failed")).toMatchObject({ place: "needs", label: "status.failed", tone: "danger" });
    }
  });

  it("stands a resting agent without a pull request under Ready", () => {
    expect(verdict(null)).toMatchObject({ place: "ready", label: "status.idle", tone: "quiet", branch: "" });
    expect(verdict(null, "idle", { news: true }).tone).toBe("ready");
    expect(verdict(github({ state: "draft" }))).toMatchObject({ place: "ready", label: "status.draft", tone: "quiet" });
  });

  it("names its branch while it has no pull request", () => {
    const branch = verdict(github({ state: "branch", number: null }), "working");
    expect(branch.branch).toBe("feat/login");
    expect(branch.requests).toEqual([]);
    expect(verdict(github({ state: "branch", number: null, owned: false })).branch).toBe("");
    expect(verdict(github({ state: "branch", number: null, branch: "main" })).branch).toBe("");
  });

  it("waits while a resting agent's pull request goes on by itself", () => {
    expect(verdict(github({ ci: ci("running") }))).toMatchObject({ place: "waiting", label: "status.checks_running", tone: "waiting" });
    expect(verdict(github({ ci: ci("pending") })).place).toBe("waiting");
    expect(verdict(github({ state: "queued" }))).toMatchObject({ place: "waiting", label: "status.queued" });
    expect(verdict(github({ auto_merge: true }))).toMatchObject({ place: "waiting", label: "status.auto_merge" });
    expect(verdict(github({ review: "review_required" }))).toMatchObject({ place: "waiting", label: "status.awaiting_review" });
  });

  it("needs the person while a resting agent's pull request is stuck", () => {
    expect(verdict(github({ ci: ci("failure"), auto_merge: true }))).toMatchObject({ place: "needs", label: "status.checks_failed", tone: "danger" });
    expect(verdict(github({ merge_status: "dirty" }))).toMatchObject({ place: "needs", label: "status.conflicts", tone: "danger" });
    expect(verdict(github({ review: "changes_requested" }))).toMatchObject({ place: "needs", label: "status.changes_requested", tone: "needs" });
  });

  it("is ready once only the merge is left", () => {
    expect(verdict(github({ merge_status: "clean" }))).toMatchObject({ place: "ready", label: "status.mergeable", tone: "ready" });
    expect(verdict(github({ review: "approved" }))).toMatchObject({ place: "ready", label: "status.mergeable" });
    expect(verdict(github())).toMatchObject({ place: "ready", label: "status.open" });
  });

  it("does not read checks, reviews or the merge from a status that could not be refreshed", () => {
    expect(verdict(github({ available: false, auto_merge: true, ci: ci("failure") }))).toMatchObject({
      place: "ready", label: "status.open", tone: "quiet",
    });
  });

  it("goes by the open pull request that asks for most", () => {
    const merged = verdict(github({ state: "merged", number: 3, others: [github({ number: 9, ci: ci("running") })] }));
    expect(merged.place).toBe("waiting");
    expect(merged.requests.map((request) => request.number)).toEqual([9, 3]);
    const several = verdict(github({ state: "queued", number: 9, others: [github({ number: 8, merge_status: "dirty" })] }));
    expect(several).toMatchObject({ place: "needs", label: "status.conflicts" });
  });

  it("tells two repositories' pull requests with the same number apart", () => {
    const status = github({ merge_status: "clean", others: [github({ repo: "owner/other", merge_status: "dirty" })] });
    expect(verdict(status)).toMatchObject({ place: "needs", label: "status.conflicts" });
  });

  it("keeps merged and closed work under Ready for a day, then folds it into Finished", () => {
    const merged = github({ state: "merged" });
    expect(verdict(merged)).toMatchObject({ place: "ready", label: "status.merged", tone: "merged" });
    expect(verdict(merged, "idle", { restedMs: REST_MS })).toMatchObject({ place: "finished", label: "status.merged" });
    expect(verdict(github({ state: "closed" }), "idle", { restedMs: REST_MS })).toMatchObject({ place: "finished", label: "status.closed", tone: "quiet" });
    // Looked at or not makes no difference: a click must not be what makes a card disappear.
    for (const restedMs of [0, REST_MS]) {
      for (const status of [null, merged]) {
        expect(verdict(status, "idle", { restedMs, news: true }).place).toBe(verdict(status, "idle", { restedMs }).place);
      }
    }
    // Work without a pull request, or with one still open, is not put away.
    expect(verdict(null, "idle", { restedMs: 5 * REST_MS }).place).toBe("ready");
    expect(verdict(github({ ci: ci("failure") }), "idle", { restedMs: 5 * REST_MS }).place).toBe("needs");
  });

  it("puts a failure away after a day, but never a question", () => {
    expect(verdict(null, "failed", { restedMs: REST_MS })).toMatchObject({ place: "finished", label: "status.failed", tone: "danger" });
    expect(verdict(null, "attention", { restedMs: 5 * REST_MS }).place).toBe("needs");
  });
});

describe("pullRequestStand", () => {
  const stand = (status: SessionGitHubStatus, at = 0) => pullRequestStand(pullRequestsOf(status)[at], status);

  it("says how an open pull request stands by its checks, its review and its merge", () => {
    expect(stand(github({ ci: ci("failure") }))).toEqual({ label: "status.checks_failed", tone: "danger" });
    expect(stand(github({ ci: ci("running") }))).toEqual({ label: "status.checks_running", tone: "waiting" });
    expect(stand(github({ merge_status: "clean" }))).toEqual({ label: "status.mergeable", tone: "ready" });
    expect(stand(github({ state: "queued" }))).toEqual({ label: "status.queued", tone: "waiting" });
  });

  it("says how a settled one ended, whatever its last checks were", () => {
    expect(stand(github({ state: "merged", ci: ci("failure") }))).toEqual({ label: "status.merged", tone: "merged" });
    expect(stand(github({ state: "closed" }))).toEqual({ label: "status.closed", tone: "quiet" });
  });

  it("reads each pull request of a thread by its own row", () => {
    const status = github({ ci: ci("success"), merge_status: "clean", others: [github({ number: 8, url: "https://github.com/owner/repo/pull/8", ci: ci("failure") })] });
    const requests = pullRequestsOf(status);
    expect(requests.map((request) => pullRequestStand(request, status).label).sort()).toEqual(["status.checks_failed", "status.mergeable"]);
  });
});

describe("boardFit", () => {
  it("stands the columns side by side only where every one of them fits", () => {
    const least = BOARD_COLUMNS.length * MIN_COLUMN_PX;
    expect(boardFit(least - 1)).toBe("stacked");
    expect(boardFit(least)).toBe("tight");
    // The width at which the last column used to be cut off.
    expect(boardFit(695)).toBe("tight");
    expect(boardFit(831)).toBe("tight");
    expect(boardFit(832)).toBe("roomy");
  });
});

describe("sortBoardItems", () => {
  it("leads with what asks for the person, then work, then the newest, looked at or not", () => {
    const item = (id: string, activity: BoardActivity, atMs: number, news = false) => ({ id, activity, atMs, news });
    const sorted = sortBoardItems([
      item("old", "idle", 1), item("new", "idle", 9), item("news", "idle", 2, true),
      item("wait", "waiting", 8), item("work", "working", 3), item("ask", "attention", 0), item("fail", "failed", 5),
    ]);
    expect(sorted.map((entry) => entry.id)).toEqual(["ask", "fail", "work", "wait", "new", "news", "old"]);
  });
});

describe("gitHubSettled", () => {
  const rest = { running: false, waiting: false, updatedMs: 100 };

  it("is settled once every pull request is finished and the thread has not moved since", () => {
    expect(gitHubSettled(rest, { answered: true, readAt: 200, status: github({ state: "merged" }) })).toBe(true);
    expect(gitHubSettled(rest, { answered: true, readAt: 200, status: null })).toBe(true);
    expect(gitHubSettled(rest, { answered: true, readAt: 200, status: github({ state: "branch", number: null }) })).toBe(true);
  });

  it("keeps following an open pull request, a thread at work and one that moved since the read", () => {
    expect(gitHubSettled(rest, { answered: true, readAt: 200, status: github() })).toBe(false);
    expect(gitHubSettled(rest, { answered: true, readAt: 200, status: github({ state: "merged", others: [github({ state: "draft" })] }) })).toBe(false);
    expect(gitHubSettled({ ...rest, running: true }, { answered: true, readAt: 200, status: null })).toBe(false);
    expect(gitHubSettled({ ...rest, waiting: true }, { answered: true, readAt: 200, status: null })).toBe(false);
    expect(gitHubSettled({ ...rest, updatedMs: 300 }, { answered: true, readAt: 200, status: null })).toBe(false);
  });

  it("is not settled before the backend has answered", () => {
    expect(gitHubSettled(rest, undefined)).toBe(false);
    expect(gitHubSettled(rest, { answered: false, readAt: null, status: null })).toBe(false);
  });
});
