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
    await folioApi.approve("r-1", "abc123");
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
      { url: "/api/folio/runs/r-1/approve", method: "POST", body: { head: "abc123" } },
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
      // A settled run older than the window: its entry of the history, without journal and review facts.
      named_runs: [{ id: "n", project: "kiln", proposal: "q", state: "merged", title: "Sort by the day written" }],
    });
    expect(data.paused).toBe(false);
    expect(data.first_visit).toBe(false);
    // An older backend does not say whether it is still reading the library.
    expect(data.syncing).toBe(false);
    expect(data.status).toEqual({ at_ms: 0, note: "", running: "", seat: "" });
    expect(data.checks).toEqual([]);
    expect(data.lessons).toEqual([]);
    // An older backend knows no record and sets no goals.
    expect(data.record).toEqual([]);
    expect(data.goals).toEqual([]);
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
    expect(data.proposals[0]).toMatchObject({ state: "proposed", needs_seal: false, rested: false, evidence: [], objection: "", level: 1 });
    expect(data.runs[0]).toMatchObject({
      state: "building",
      stage: "worktree",
      journal: [],
      changed: [],
      critic: { verdict: "", findings: [] },
      pr: { number: 4, url: "", draft: false, checks: "" },
    });
    expect(data.named_runs).toHaveLength(1);
    expect(data.named_runs![0]).toMatchObject({
      id: "n",
      state: "merged",
      title: "Sort by the day written",
      journal: [],
      changed: [],
      tests: "",
      critic: { verdict: "", findings: [] },
    });
    // An older backend sends no named runs.
    expect(normalizeOverview({}).named_runs).toEqual([]);
  });

  it("gives whole records and goals for a record with holes in it", () => {
    const data = normalizeOverview({
      record: [
        {
          project: "kiln",
          cells: [
            {
              kind: "fix",
              settled: 3,
              clean: 2,
              progress: { verdict: "better" },
              // A run without an id, one with an outcome this build cannot draw, and more than five.
              last: [{ outcome: "clean" }, { id: "r0", outcome: "vanished" }, ...[1, 2, 3, 4, 5, 6].map((n) => ({ id: `r${n}`, outcome: "clean" }))],
              standing: "thriving",
            },
            { kind: "test", level: 2, settled: 9, standing: "losing" },
          ],
          sources: [{ source: "scout", declined: 3, at_ms: 7, rest: { since_ms: 5 } }, { source: "idea", at_ms: "soon" }],
        },
      ],
      goals: [
        { id: "g", project: "kiln", kind: "level", subject: "1", target: 3, span: 5, progress: { counted: 2 } },
        { id: "x", project: "kiln", kind: "something-new" },
      ],
    });
    const [cell] = data.record[0].cells;
    expect(cell).toMatchObject({ source: "scout", kind: "fix", level: 1, settled: 3, clean: 2, declined: 0, nudges: 0, mastered: false });
    // Its last runs: only whole ones, five at most; a standing this build does not know is none.
    expect(cell.last.map((run) => run.id)).toEqual(["r1", "r2", "r3", "r4", "r5"]);
    expect(cell.standing).toBe("");
    // An older backend names no runs; what it reports about a cell is kept.
    expect(data.record[0].cells[1]).toMatchObject({ last: [], standing: "losing" });
    // A verdict that came without its counts is not shown as a verdict.
    expect(cell.progress).toEqual({ verdict: "too_few", settled: 0, needed: 0, recent: null, before: null });
    expect(data.record[0].sources).toEqual([
      {
        source: "scout",
        proposed: 0,
        started: 0,
        declined: 3,
        discarded: 0,
        merged: 0,
        at_ms: 7,
        rest: { since_ms: 5, until_ms: 0, declined: 0, discarded: 0 },
      },
      // A time that is not a number, or none from an older backend, is no time.
      { source: "idea", proposed: 0, started: 0, declined: 0, discarded: 0, merged: 0, at_ms: 0, rest: null },
    ]);
    // A goal of a kind this page has no sentence for is left out.
    expect(data.goals).toEqual([
      {
        id: "g",
        project: "kiln",
        kind: "level",
        subject: "1",
        target: 3,
        span: 5,
        unit: "runs",
        baseline: { counted: 0, value: 0 },
        state: "open",
        progress: { counted: 2, value: 0 },
        opened_ms: 0,
        settled_ms: 0,
        // An older backend sends no bet: the goal reads with it empty.
        trigger: { kind: "", runs: [], proposals: [] },
        prediction: null,
        guardrails: [],
        parents: [],
        reason: { code: "", guardrails: [], by: "", text: "", until_ms: 0 },
        // Nor the person's marks, what its window counted, or what followed it.
        origin: "assistant",
        pinned: false,
        locked: false,
        window: [],
        behind: [],
        lesson: null,
        cause: null,
      },
    ]);
  });

  it("gives whole capability maps, and none for a backend that has no map", () => {
    expect(normalizeOverview({}).capabilities).toEqual([]);
    const data = normalizeOverview({
      capabilities: [
        {
          project: "kiln",
          revision: "abc",
          surfaces: { sorted: 40 },
          entries: [
            { id: "c", job: "schedule a firing", state: "stale", evidence: [{ kind: "route", path: "api.go", text: "POST /firings", gone: true }, { path: "README.md", kind: "riddle" }] },
            { id: "d", job: "export a glaze list", state: "something-new", edited: true },
          ],
        },
      ],
    });
    expect(data.capabilities).toEqual([
      {
        project: "kiln",
        revision: "abc",
        // Without the word of the backend the map is not called complete.
        complete: false,
        surfaces: { sorted: 40, of: 0 },
        stale: { count: 0, of: 0 },
        entries: [
          {
            id: "c",
            project: "",
            job: "schedule a firing",
            area: "",
            state: "stale",
            edited: false,
            revision: "",
            evidence: [
              { kind: "route", path: "api.go", text: "POST /firings", gone: true },
              { kind: "file", path: "README.md", text: "", gone: false },
            ],
          },
          { id: "d", project: "", job: "export a glaze list", area: "", state: "current", edited: true, revision: "", evidence: [] },
        ],
      },
    ]);
  });

  it("reads a goal as a bet: trigger, prediction, guardrails, parents and how it ended", () => {
    const [cost, early, odd] = normalizeOverview({
      goals: [
        {
          id: "g",
          project: "kiln",
          kind: "nudges",
          state: "met_at_a_cost",
          progress: { counted: 5, value: 1, guardrails: [] },
          trigger: { kind: "many_follow_ups", runs: ["r1", "r2", 3], proposals: null },
          prediction: { value: 3, span: 5, so_far: { counted: 9, value: 3 }, too_few: false, needed: 3 },
          guardrails: [
            { metric: "clean_runs", baseline: { counted: 5, value: 4 }, reading: { counted: 5, value: 2 }, fell: true, too_few: false },
            { baseline: { counted: 5, value: 4 } },
          ],
          parents: [{ kind: "lesson", id: "17" }, { kind: "goal", id: "f" }, { kind: "goal" }],
          reason: { code: "guardrail_fell", guardrails: ["clean_runs"] },
        },
        {
          id: "h",
          project: "kiln",
          kind: "level",
          state: "superseded",
          prediction: { value: null, span: 5, so_far: { counted: 1, value: 1 }, too_few: true, needed: 3 },
          reason: { code: "level_fell", by: "n" },
        },
        // A state this page does not know reads as open; a prediction without a number says too few.
        { id: "i", project: "kiln", kind: "source", state: "paused", prediction: { span: 4, so_far: {} }, reason: "?" },
      ],
    }).goals;
    expect(cost.state).toBe("met_at_a_cost");
    expect(cost.progress).toEqual({ counted: 5, value: 1 });
    expect(cost.trigger).toEqual({ kind: "many_follow_ups", runs: ["r1", "r2"], proposals: [] });
    expect(cost.prediction).toEqual({ value: 3, span: 5, so_far: { counted: 9, value: 3 }, too_few: false, needed: 3 });
    expect(cost.guardrails).toEqual([
      { metric: "clean_runs", baseline: { counted: 5, value: 4 }, reading: { counted: 5, value: 2 }, fell: true, too_few: false },
    ]);
    expect(cost.parents).toEqual([
      { kind: "lesson", id: "17" },
      { kind: "goal", id: "f" },
    ]);
    expect(cost.reason).toEqual({ code: "guardrail_fell", guardrails: ["clean_runs"], by: "", text: "", until_ms: 0 });
    expect(early.state).toBe("superseded");
    expect(early.prediction).toEqual({ value: null, span: 5, so_far: { counted: 1, value: 1 }, too_few: true, needed: 3 });
    expect(early.reason).toEqual({ code: "level_fell", guardrails: [], by: "n", text: "", until_ms: 0 });
    expect(odd.state).toBe("open");
    expect(odd.prediction).toEqual({ value: null, span: 4, so_far: { counted: 0, value: 0 }, too_few: true, needed: 0 });
    expect(odd.reason).toEqual({ code: "", guardrails: [], by: "", text: "", until_ms: 0 });
  });

  it("reads what a goal counted, what led to it, the person's marks, its lesson and the cause of a miss", () => {
    const [missed, given, bare] = normalizeOverview({
      goals: [
        {
          id: "m",
          project: "kiln",
          kind: "level",
          state: "missed",
          pinned: true,
          locked: "yes",
          window: [
            { id: "r1", kind: "run", title: "Fix the kiln clock", outcome: "clean", run: "r1", at_ms: 5 },
            // A kind this page does not know is a run; an entry without an id is no entry.
            { id: "p1", kind: "idea", outcome: "discarded", at_ms: "soon" },
            { title: "no id" },
          ],
          behind: [{ id: "p2", kind: "proposal", title: "Cut the glaze step", outcome: "declined", run: "", at_ms: 3 }],
          followed: { lesson: { id: "7", text: "Folio missed its own goal", ts_ms: 9 } },
          cause: { code: "execution", evidence: [{ run: "r1", quote: "the test was never run" }, { note: "neither" }], until_ms: 0 },
        },
        // A cause the backend kept in the reason, as a bare word, and the person's own reason.
        {
          id: "n",
          project: "kiln",
          kind: "source",
          state: "given_up",
          origin: "person",
          reason: { code: "not_this_one", text: "Not now", until_ms: 40, cause: "wrong_goal" },
        },
        { id: "o", project: "kiln", kind: "nudges", followed: { lesson: "?" }, cause: 3 },
      ],
    }).goals;
    expect(missed.pinned).toBe(true);
    // Only `true` locks: a word from an odd backend is no lock.
    expect(missed.locked).toBe(false);
    expect(missed.window).toEqual([
      { id: "r1", kind: "run", title: "Fix the kiln clock", outcome: "clean", run: "r1", at_ms: 5 },
      { id: "p1", kind: "run", title: "", outcome: "discarded", run: "", at_ms: 0 },
    ]);
    expect(missed.behind).toEqual([{ id: "p2", kind: "proposal", title: "Cut the glaze step", outcome: "declined", run: "", at_ms: 3 }]);
    expect(missed.lesson).toEqual({ id: "7", text: "Folio missed its own goal", ts_ms: 9 });
    // Evidence with neither a run nor a quote says nothing, so it is left out.
    expect(missed.cause).toEqual({ code: "execution", evidence: [{ run: "r1", quote: "the test was never run" }], until_ms: 0 });
    expect(given.origin).toBe("person");
    expect(given.reason).toMatchObject({ code: "not_this_one", text: "Not now", until_ms: 40 });
    expect(given.cause).toEqual({ code: "wrong_goal", evidence: [], until_ms: 0 });
    // Nothing the backend did not say: no lesson, no cause.
    expect(bare.lesson).toBeNull();
    expect(bare.cause).toBeNull();
    expect(bare.origin).toBe("assistant");
  });

  it("reads the first answer, sent before the project library has been read", () => {
    const data = normalizeOverview({ first_visit: true, syncing: true, projects: [] });
    expect(data.syncing).toBe(true);
    expect(data.first_visit).toBe(true);
    expect(data.projects).toEqual([]);
  });

  it("survives an answer that is not an object", () => {
    expect(normalizeOverview(null).projects).toEqual([]);
    expect(normalizeDiff("nope")).toEqual({ files: [], patch: "", truncated: false, base: "", head: "", commits: [] });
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
    expect(["merged", "closed", "failed", "declined", "stopped"].every((state) => isSettled({ state } as never))).toBe(true);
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
