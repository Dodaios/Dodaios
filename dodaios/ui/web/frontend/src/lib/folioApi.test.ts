/**
 * The Folio client: every route is called as the backend expects it, a failure
 * carries the backend's own sentence and status, an answer with holes in it
 * still gives the page whole records, and a run's stage maps onto the loop.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  FolioApiError,
  LOOP_STEPS,
  aboveLevel,
  folioApi,
  isDropped,
  isSettled,
  loopDone,
  loopStep,
  normalizeDiff,
  normalizeOverview,
} from "@/lib/folioApi";
import { firstVisitOverview, localDiff, workingOverview } from "@/views/folio/testFixtures";

type Call = { url: string; method: string; body: unknown };

function answering(body: unknown, status = 200) {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({
        url: String(input),
        method: init?.method ?? "GET",
        body: typeof init?.body === "string" ? JSON.parse(init.body) : undefined,
      });
      return new Response(body === undefined ? "" : JSON.stringify(body), { status });
    }),
  );
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("folioApi routes", () => {
  it("reads the overview from /api/folio", async () => {
    const calls = answering(workingOverview(1_000_000_000));
    const data = await folioApi.overview();
    expect(calls).toEqual([{ url: "/api/folio", method: "GET", body: undefined }]);
    expect(data.projects.map((p) => p.key)).toEqual(["harbor-notes", "tide-table", "kiln"]);
  });

  it("sends every action to its route with the body the backend reads", async () => {
    const calls = answering({ ok: true });
    await folioApi.setProject("harbor notes", { choice: "off" });
    await folioApi.setProject("kiln", { mode: 3 });
    await folioApi.confirm();
    await folioApi.pause(true);
    await folioApi.propose("kiln", "A title", "An order");
    await folioApi.seal("p-1");
    await folioApi.discard("p-1");
    await folioApi.discard("p-2", "not now");
    await folioApi.approve("r-1");
    await folioApi.requestChanges("r-1", "Round later.");
    await folioApi.reject("r-1");
    await folioApi.stop("r-1");
    await folioApi.scout("kiln");
    expect(calls).toEqual([
      { url: "/api/folio/projects/harbor%20notes", method: "PUT", body: { choice: "off" } },
      { url: "/api/folio/projects/kiln", method: "PUT", body: { mode: 3 } },
      { url: "/api/folio/confirm", method: "POST", body: {} },
      { url: "/api/folio/pause", method: "POST", body: { paused: true } },
      { url: "/api/folio/proposals", method: "POST", body: { project: "kiln", title: "A title", prompt: "An order" } },
      { url: "/api/folio/proposals/p-1/seal", method: "POST", body: {} },
      { url: "/api/folio/proposals/p-1/discard", method: "POST", body: {} },
      { url: "/api/folio/proposals/p-2/discard", method: "POST", body: { note: "not now" } },
      { url: "/api/folio/runs/r-1/approve", method: "POST", body: {} },
      { url: "/api/folio/runs/r-1/changes", method: "POST", body: { text: "Round later." } },
      { url: "/api/folio/runs/r-1/reject", method: "POST", body: {} },
      { url: "/api/folio/runs/r-1/stop", method: "POST", body: {} },
      { url: "/api/folio/scout", method: "POST", body: { project: "kiln" } },
    ]);
  });

  it("reads a run's diff", async () => {
    const calls = answering(localDiff());
    const diff = await folioApi.diff("r-units");
    expect(calls[0].url).toBe("/api/folio/runs/r-units/diff");
    expect(diff.files.map((f) => f.path)).toEqual(["tide/format.py", "tests/test_format.py"]);
    expect(diff.patch).toContain("@@ -12,9 +12,13 @@");
  });

  it("rethrows a failure with the backend's sentence and the status", async () => {
    answering({ detail: "No coding agent is signed in." }, 409);
    const error = await folioApi.seal("p-1").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(FolioApiError);
    expect((error as FolioApiError).message).toBe("No coding agent is signed in.");
    expect((error as FolioApiError).status).toBe(409);
  });

  it("names the status when a failure carries no sentence", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("<html>bad gateway</html>", { status: 502 })));
    const error = await folioApi.overview().catch((e: unknown) => e);
    expect((error as FolioApiError).message).toBe("HTTP 502");
    expect((error as FolioApiError).status).toBe(502);
  });

  it("takes an action that answers with nothing as done", async () => {
    answering(undefined, 200);
    await expect(folioApi.stop("r-1")).resolves.toBeNull();
  });
});

describe("normalizeOverview", () => {
  it("leaves a complete answer as it came", () => {
    const working = workingOverview(1_000_000_000);
    expect(normalizeOverview(JSON.parse(JSON.stringify(working)))).toEqual(working);
    const first = firstVisitOverview();
    expect(normalizeOverview(JSON.parse(JSON.stringify(first)))).toEqual(first);
  });

  it("gives whole records for an answer with holes in it", () => {
    const data = normalizeOverview({
      projects: [{ key: "kiln" }],
      proposals: [{ id: "p", project: "kiln", title: "T" }],
      runs: [{ id: "r", project: "kiln", proposal: "p", pr: { number: 4 } }],
    });
    expect(data.paused).toBe(false);
    expect(data.first_visit).toBe(false);
    // An older backend does not say whether it is still reading the library.
    expect(data.syncing).toBe(false);
    expect(data.status).toEqual({ at_ms: 0, note: "", running: "", seat: "" });
    expect(data.checks).toEqual([]);
    expect(data.lessons).toEqual([]);
    expect(data.projects[0]).toMatchObject({
      key: "kiln",
      name: "kiln",
      host: "local",
      choice: "auto",
      mode: 1,
      blocked: "",
      level: { now: 1, settled: 0, merged: 0, clean: 0 },
      activity: { commits_14d: 0, threads_14d: 0, opened_days_ago: null, score: 0 },
    });
    expect(data.proposals[0]).toMatchObject({ state: "proposed", needs_seal: false, evidence: [], objection: "", level: 1 });
    expect(data.runs[0]).toMatchObject({
      state: "building",
      stage: "worktree",
      journal: [],
      changed: [],
      critic: { verdict: "", findings: [] },
      pr: { number: 4, url: "", draft: false, checks: "" },
    });
  });

  it("reads the first answer, sent before the project library has been read", () => {
    const data = normalizeOverview({ first_visit: true, syncing: true, projects: [] });
    expect(data.syncing).toBe(true);
    expect(data.first_visit).toBe(true);
    expect(data.projects).toEqual([]);
  });

  it("survives an answer that is not an object", () => {
    expect(normalizeOverview(null).projects).toEqual([]);
    expect(normalizeDiff("nope")).toEqual({ files: [], patch: "", truncated: false });
  });

  it("keeps a mode or level it does not know inside the range the page draws", () => {
    const [project] = normalizeOverview({ projects: [{ key: "k", mode: 7, level: { now: 9 } }] }).projects;
    expect(project.mode).toBe(1);
    expect(project.level.now).toBe(1);
  });
});

describe("reading a run and a proposal", () => {
  it("maps every stage onto one of the loop's five steps", () => {
    expect(LOOP_STEPS).toEqual(["observe", "hypothesize", "experiment", "verify", "learn"]);
    expect(loopStep("worktree")).toBe("experiment");
    expect(loopStep("coding")).toBe("experiment");
    expect(loopStep("judging")).toBe("verify");
    expect(loopStep("critic")).toBe("verify");
    expect(loopStep("pushing")).toBe("verify");
    expect(loopStep("review")).toBe("verify");
    expect(loopStep("landing")).toBe("learn");
    expect(loopStep("done")).toBe("learn");
    // A stage from a newer backend still stands somewhere.
    expect(loopStep("something-new")).toBe("experiment");
    expect(loopDone("done")).toBe(true);
    expect(loopDone("landing")).toBe(false);
  });

  it("knows a settled run, a dropped proposal and work above the level", () => {
    expect(["merged", "closed", "failed", "stopped"].every((state) => isSettled({ state } as never))).toBe(true);
    expect(isSettled({ state: "building" })).toBe(false);
    expect(isSettled({ state: "review" })).toBe(false);
    expect(isDropped({ state: "discarded", run: "" })).toBe(true);
    expect(isDropped({ state: "failed", run: "r-1" })).toBe(false);
    expect(isDropped({ state: "proposed", run: "" })).toBe(false);
    const project = { level: { now: 2, settled: 9, merged: 7, clean: 5 } } as const;
    expect(aboveLevel({ level: 3 }, project)).toBe(true);
    expect(aboveLevel({ level: 2 }, project)).toBe(false);
  });
});
