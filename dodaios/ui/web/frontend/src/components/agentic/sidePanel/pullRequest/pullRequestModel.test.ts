import { describe, expect, it } from "vitest";
import type { Detail } from "@/views/codeReview/api";
import { detail, HEAD } from "./pullRequest.fixture";
import {
  settle, checkStatus, checksOf, checksState, checksSummary, conversation, mergeBlocked, mergeMethods, ordered, pickMergeMethod,
  primaryControl, showsItem, timeline, viewerApproved,
} from "./pullRequestModel";
import { pullRequestOfUrl } from "@/store/idePullRequest";

const withChecks = (...nodes: object[]) => ({
  commits: { nodes: [{ commit: { statusCheckRollup: { state: "PENDING", contexts: { totalCount: nodes.length, nodes } } } }] },
});

describe("checks", () => {
  it("reads check runs and commit statuses alike", () => {
    expect(checkStatus({ status: "IN_PROGRESS" })).toBe("pending");
    expect(checkStatus({ status: "COMPLETED", conclusion: "TIMED_OUT" })).toBe("failure");
    expect(checkStatus({ status: "COMPLETED", conclusion: "ACTION_REQUIRED" })).toBe("action");
    expect(checkStatus({ status: "COMPLETED", conclusion: "SKIPPED" })).toBe("skipped");
    expect(checkStatus({ state: "EXPECTED" })).toBe("pending");
    expect(checkStatus({ state: "ERROR" })).toBe("failure");
  });

  it("sums them up the way the header shows them", () => {
    const pr = detail(withChecks(
      { name: "a", status: "COMPLETED", conclusion: "SUCCESS" },
      { name: "b", status: "COMPLETED", conclusion: "SKIPPED" },
      { name: "c", status: "QUEUED" },
    ));
    expect(checksState(checksOf(pr))).toBe("pending");
    expect(checksSummary(checksOf(pr))).toEqual({ key: "checks_running", vars: { running: 1, total: 3 } });
    const done = checksOf(pr).map((check) => ({ ...check, status: check.status === "pending" ? "success" as const : check.status }));
    expect(checksSummary(done)).toEqual({ key: "checks_passing", vars: { passed: 2, total: 3 } });
    expect(checksSummary([])).toEqual({ key: "checks_none", vars: {} });
  });
});

describe("the primary control", () => {
  const control = (extra: Partial<Detail>) => {
    const pr = detail(extra);
    return primaryControl(pr, checksState(checksOf(pr)));
  };

  it("follows where the pull request stands", () => {
    expect(control({})).toBe("merge");
    expect(control({ state: "MERGED" })).toBe("merged");
    expect(control({ state: "CLOSED" })).toBe("closed");
    expect(control({ mergeable: "CONFLICTING", isDraft: true })).toBe("resolve");
    expect(control({ isDraft: true })).toBe("ready");
    expect(control({ isDraft: true, viewerCanUpdate: false })).toBeNull();
    expect(control({ isInMergeQueue: true, mergeQueueEntry: { position: 2 } })).toBe("queued");
    expect(control({ autoMergeRequest: { mergeMethod: "SQUASH" } })).toBe("armed");
    expect(control(withChecks({ name: "slow", status: "IN_PROGRESS" }))).toBe("auto");
    // A feature bet's prototype is never merged: open, it shows that and nothing to merge with.
    expect(control({ neverMerged: true })).toBe("never");
    expect(control({ ...withChecks({ name: "slow", status: "IN_PROGRESS" }), neverMerged: true })).toBe("never");
    expect(control({ neverMerged: true, state: "MERGED" })).toBe("merged");
    // Queued all the same (on github.com), it may merge at its turn: it shows the queue.
    expect(control({ neverMerged: true, isInMergeQueue: true, mergeQueueEntry: { position: 1 } })).toBe("queued");
    expect(control({ neverMerged: true, mergeQueueEntry: { position: 2 } })).toBe("queued");
    // Armed for auto-merge all the same (on github.com), GitHub merges it once its checks
    // pass: it shows that, never "Never merged".
    expect(control({ neverMerged: true, autoMergeRequest: { mergeMethod: "SQUASH" } })).toBe("armed");
    expect(control({ ...withChecks({ name: "slow", status: "IN_PROGRESS" }), viewerCanEnableAutoMerge: false })).toBe("merge");
  });

  it("offers no merge to someone who cannot merge", () => {
    expect(control({ repository: { ...detail().repository, viewerPermission: "READ" } })).toBeNull();
    expect(control({ repository: { viewerPermission: "ADMIN", squashMergeAllowed: false, mergeCommitAllowed: false, rebaseMergeAllowed: false } })).toBeNull();
    expect(control({ repository: { viewerPermission: "ADMIN", squashMergeAllowed: false, mergeCommitAllowed: false, rebaseMergeAllowed: false }, isMergeQueueEnabled: true })).toBe("merge");
  });

  it("names what blocks a merge", () => {
    expect(mergeBlocked(detail({ mergeStateStatus: "BLOCKED" }))).toBe("blocked");
    expect(mergeBlocked(detail({ mergeStateStatus: "BEHIND" }))).toBe("behind");
    expect(mergeBlocked(detail({ mergeStateStatus: "UNSTABLE" }))).toBeNull();
  });

  it("keeps the chosen merge method only where the repository allows it", () => {
    const allowed = mergeMethods(detail());
    expect(allowed).toEqual(["MERGE", "SQUASH"]);
    expect(pickMergeMethod(allowed, "SQUASH")).toBe("SQUASH");
    expect(pickMergeMethod(allowed, "REBASE")).toBe("MERGE");
  });
});

describe("the conversation", () => {
  const note = (login: string, createdAt: string, extra: object = {}) => ({ author: { login }, body: "text", createdAt, url: `u-${login}-${createdAt}`, ...extra });
  const pr = detail({
    comments: { totalCount: 2, nodes: [note("sam", "2026-12-01T10:00:00Z"), note("ci[bot]", "2026-12-01T11:00:00Z")] },
    reviews: { totalCount: 3, nodes: [
      note("me", "2026-12-01T12:00:00Z", { state: "CHANGES_REQUESTED" }),
      note("me", "2026-12-01T13:00:00Z", { state: "APPROVED", body: "" }),
      note("kim", "2026-12-01T14:00:00Z", { state: "COMMENTED", body: "" }),
    ] },
    reviewThreads: { totalCount: 1, nodes: [{ path: "a.ts", line: 4, originalLine: 4, diffSide: "RIGHT", isResolved: true, isOutdated: false,
      comments: { totalCount: 1, nodes: [note("kim", "2026-12-01T15:00:00Z")] } }] },
  });

  it("lists comments, verdicts and line comments, but no empty review shells", () => {
    const items = conversation(pr);
    expect(items.map((item) => item.kind)).toEqual(["comment", "comment", "review", "review", "thread"]);
    expect(items[1].bot).toBe(true);
    expect(items[4]).toMatchObject({ path: "a.ts:4", settled: true });
  });

  it("filters bots and settled threads and orders by time", () => {
    const items = conversation(pr);
    const shown = items.filter((item) => showsItem(item, { bots: false, settled: false }));
    expect(shown.map((item) => item.author?.login)).toEqual(["sam", "me", "me"]);
    expect(ordered(shown, "newest")[0].createdAt).toBe("2026-12-01T13:00:00Z");
  });

  it("knows the viewer's own latest verdict", () => {
    expect(viewerApproved(pr)).toBe(true);
    expect(viewerApproved(detail())).toBe(false);
  });

  it("builds a timeline from the opening to the merge", () => {
    const merged = detail({
      ...pr, state: "MERGED", mergedAt: "2026-12-02T08:00:00Z", mergedBy: { login: "me" },
      history: { totalCount: 1, nodes: [{ commit: { oid: HEAD, messageHeadline: "Add a panel", committedDate: "2026-12-01T08:30:00Z", author: { name: "Sam" } } }] },
    });
    const entries = timeline(merged);
    expect(entries[0].kind).toBe("opened");
    expect(entries[1]).toMatchObject({ kind: "commit", sha: HEAD });
    expect(entries.at(-1)).toMatchObject({ kind: "merged", actor: "me" });
  });
});

describe("pull request links", () => {
  it("accepts GitHub pull request addresses and short references only", () => {
    expect(pullRequestOfUrl("https://github.com/org/app/pull/12")).toEqual({ repo: "org/app", number: 12 });
    expect(pullRequestOfUrl("https://github.com/org/app/pull/12/files?w=1")).toEqual({ repo: "org/app", number: 12 });
    expect(pullRequestOfUrl("org/app#7")).toEqual({ repo: "org/app", number: 7 });
    for (const other of ["https://github.com/org/app/issues/12", "https://github.com.evil.test/org/app/pull/1",
      "https://github.com/org/../pull/1", "https://github.com/org/app/pull/0", "javascript:alert(1)"]) {
      expect(pullRequestOfUrl(other)).toBeNull();
    }
  });
});

describe("an accepted decision", () => {
  const at = "2026-12-02T08:00:00Z";
  it("shows on the pull request before GitHub is read again", () => {
    const pr = detail({ isDraft: true, labels: { nodes: [{ name: "bug", color: "d73a4a" }] },
      repository: { ...detail().repository, labels: { nodes: [{ name: "ide", color: "0e8a16" }] } } });
    expect(settle(pr, { action: "READY" }).isDraft).toBe(false);
    expect(settle(pr, { action: "ENABLE", method: "SQUASH" }).autoMergeRequest).toEqual({ mergeMethod: "SQUASH" });
    expect(settle(pr, { action: "MERGE" }, at)).toMatchObject({ state: "MERGED", mergedAt: at, mergedBy: { login: "me" } });
    const queued = settle({ ...pr, isMergeQueueEnabled: true, labels: { nodes: [{ name: "awaiting-approval", color: "fbca04" }] } }, { action: "MERGE", method: "SQUASH" });
    expect(queued).toMatchObject({ state: "OPEN", autoMergeRequest: { mergeMethod: "SQUASH" }, labels: { nodes: [] } });
    expect(settle(pr, { action: "ADD_LABEL", text: "ide" }).labels.nodes).toEqual([{ name: "bug", color: "d73a4a" }, { name: "ide", color: "0e8a16" }]);
    expect(settle(pr, { action: "REMOVE_LABEL", text: "bug" }).labels.nodes).toEqual([]);
    expect(settle(pr, { action: "APPROVE" }, at).reviews.nodes.at(-1)).toMatchObject({ state: "APPROVED", author: { login: "me" } });
    expect(settle(pr, { action: "NOTE", text: " Thanks " }, at).comments.nodes.at(-1)).toMatchObject({ body: "Thanks", createdAt: at });
  });

  it("settles only the review thread it names", () => {
    const thread = (id: string) => ({ id, path: "a.ts", line: 1, originalLine: 1, diffSide: "RIGHT", isResolved: false, isOutdated: false,
      comments: { nodes: [], totalCount: 0 } });
    const pr = detail({ reviewThreads: { totalCount: 2, nodes: [thread("A"), thread("B")] } });
    const resolved = settle(pr, { action: "RESOLVE", thread: "B" });
    expect(resolved.reviewThreads.nodes.map((entry) => entry.isResolved)).toEqual([false, true]);
    const replied = settle(pr, { action: "REPLY", thread: "A", text: "Done" });
    expect(replied.reviewThreads.nodes[0].comments).toMatchObject({ totalCount: 1, nodes: [{ body: "Done" }] });
  });
});
