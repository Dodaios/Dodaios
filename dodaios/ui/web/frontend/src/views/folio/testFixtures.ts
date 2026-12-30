/**
 * Sample answers of `/api/folio`, as the backend sends them, for the Folio
 * tests and for looking at the page without a backend. Never imported by the
 * app itself. The projects, people and findings are invented.
 */
import type {
  FolioCheck,
  FolioDiff,
  FolioGoal,
  FolioLesson,
  FolioOverview,
  FolioProject,
  FolioProposal,
  FolioRecord,
  FolioRun,
} from "@/lib/folioApi";

const MIN = 60_000;
const HOUR = 60 * MIN;
const DAY = 24 * HOUR;

export function sampleProject(overrides: Partial<FolioProject> = {}): FolioProject {
  return {
    key: "harbor-notes",
    name: "Harbor Notes",
    folder: "C:/code/harbor-notes",
    repo: "example/harbor-notes",
    host: "github",
    enabled: true,
    choice: "auto",
    active: true,
    activity: { commits_14d: 23, threads_14d: 6, opened_days_ago: 0, score: 82 },
    mode: 1,
    level: { now: 2, settled: 9, merged: 7, clean: 5 },
    blocked: "",
    counts: { proposed: 3, running: 1, review: 1, merged: 7, failed: 1 },
    ...overrides,
  };
}

/** The first answer of all: the project library is still being read, so there is no project to show yet. */
export function readingOverview(): FolioOverview {
  return {
    paused: false,
    investigations: [],
    capabilities: [],
    research_wait: "",
    first_visit: true,
    syncing: true,
    status: { at_ms: 0, note: "", running: "", seat: "" },
    projects: [],
    proposals: [],
    runs: [],
    named_runs: [],
    checks: [],
    lessons: [],
    record: [],
    goals: [],
    worth: { asking: true, question: null },
  };
}

/** The first visit: six projects, one of them in use. */
export function firstVisitOverview(): FolioOverview {
  const quiet = (key: string, name: string, extra: Partial<FolioProject> = {}): FolioProject =>
    sampleProject({
      key,
      name,
      folder: `C:/code/${key}`,
      repo: `example/${key}`,
      enabled: false,
      active: false,
      activity: { commits_14d: 0, threads_14d: 0, opened_days_ago: 40, score: 3 },
      level: { now: 1, settled: 0, merged: 0, clean: 0 },
      counts: { proposed: 0, running: 0, review: 0, merged: 0, failed: 0 },
      ...extra,
    });
  return {
    paused: false,
    investigations: [],
    capabilities: [],
    research_wait: "",
    first_visit: true,
    syncing: false,
    status: { at_ms: 0, note: "", running: "", seat: "" },
    projects: [
      sampleProject({ level: { now: 1, settled: 0, merged: 0, clean: 0 }, counts: { proposed: 0, running: 0, review: 0, merged: 0, failed: 0 } }),
      quiet("tide-table", "Tide Table", {
        repo: "",
        host: "local",
        activity: { commits_14d: 1, threads_14d: 0, opened_days_ago: 9, score: 14 },
      }),
      quiet("kiln", "Kiln", { activity: { commits_14d: 0, threads_14d: 0, opened_days_ago: 31, score: 4 } }),
      quiet("loom", "Loom", { activity: { commits_14d: 0, threads_14d: 1, opened_days_ago: 18, score: 9 } }),
      quiet("sextant", "Sextant", {
        repo: "",
        host: "local",
        activity: { commits_14d: 0, threads_14d: 0, opened_days_ago: null, score: 0 },
      }),
      quiet("almanac", "Almanac", {
        activity: { commits_14d: 0, threads_14d: 0, opened_days_ago: 63, score: 1 },
        blocked: "The folder has changes that are not committed. Commit or discard them first.",
      }),
    ],
    proposals: [],
    runs: [],
    named_runs: [],
    checks: [],
    lessons: [],
    record: [],
    goals: [],
    // Nothing was asked yet: the question is on and the page shows none.
    worth: { asking: true, question: null },
  };
}

function proposals(now: number): FolioProposal[] {
  const base = {
    project: "harbor-notes",
    hypothesis: "",
    measure: "",
    objection: "",
    evidence: [] as string[],
    rested: false,
    note: "",
    run: "",
  };
  return [
    {
      ...base,
      id: "p-mic",
      source: "signal",
      kind: "fix",
      title: "Keep the chosen microphone after a restart",
      why: "Two people said in the team chat this week that the settings page shows the system microphone again after the app was closed.",
      prompt:
        "The settings page loses the chosen microphone after a restart.\n\nFind where the device id is written and where it is read on start. The value must be read only after the device list has loaded.\n\nAdd a test that starts with a saved id and a device list that arrives late.",
      size: "small",
      level: 2,
      evidence: ["team chat, 27 Nov", "src/settings/audio.ts:88"],
      state: "proposed",
      needs_seal: true,
      created_ms: now - 50 * MIN,
      updated_ms: now - 50 * MIN,
    },
    {
      ...base,
      id: "p-sync",
      source: "scout",
      kind: "exploration",
      title: "Does the retry loop hide the real sync failure?",
      why: "Sync errors reach the log as timeouts only. The retry wrapper catches every error and tries again five times, so the first cause is never written down.",
      prompt:
        "Explore, do not fix yet.\n\nRecord the first error of every sync attempt before the retry wrapper swallows it. Run the sync suite twenty times and collect what the first errors are.\n\nWrite the finding into docs/findings/sync-retries.md.",
      hypothesis: "Most sync timeouts are a rejected token on the first attempt, not a slow server.",
      measure: "The share of failed sync runs whose first error is an auth error, over twenty runs.",
      objection: "Twenty runs on one machine say little about slow networks. Name the limit in the finding.",
      size: "medium",
      level: 3,
      evidence: ["logs/sync.log", "src/sync/retry.ts:31"],
      state: "proposed",
      needs_seal: true,
      created_ms: now - 3 * HOUR,
      updated_ms: now - 3 * HOUR,
    },
    {
      ...base,
      id: "p-export",
      source: "idea",
      kind: "test",
      title: "A test for exporting an empty notebook",
      why: "The export code has a branch for an empty notebook that no test reaches.",
      prompt: "Add a test that exports an empty notebook and checks that the file holds the header and nothing else.",
      size: "small",
      level: 1,
      evidence: ["src/export/markdown.ts:52"],
      state: "queued",
      needs_seal: false,
      created_ms: now - 6 * HOUR,
      updated_ms: now - 20 * MIN,
    },
    // The proposals behind the runs below.
    {
      ...base,
      id: "p-search",
      source: "scout",
      kind: "fix",
      title: "Search finds notes with accents",
      why: "The search compares letters exactly, so a word with an accent is only found when it is typed with the accent.",
      prompt: "Make the note search ignore accents on both sides of the comparison.",
      size: "small",
      level: 2,
      state: "running",
      needs_seal: false,
      run: "r-search",
      created_ms: now - 5 * HOUR,
      updated_ms: now - 4 * MIN,
    },
    {
      ...base,
      id: "p-paste",
      source: "issue",
      kind: "fix",
      title: "Pasting a picture keeps its file name",
      why: "Pasted pictures are all saved as image.png, so the second one replaces the first.",
      prompt: "Give every pasted picture a name of its own.",
      size: "small",
      level: 2,
      state: "review",
      needs_seal: false,
      run: "r-paste",
      created_ms: now - 9 * HOUR,
      updated_ms: now - 35 * MIN,
    },
    {
      ...base,
      id: "p-dates",
      source: "scout",
      kind: "fix",
      title: "Sort notes by the day they were written",
      why: "The list sorts by the file's change time, so a note moves to the top when it is only opened.",
      prompt: "Sort the note list by the date in the note, not by the file time.",
      size: "small",
      level: 1,
      state: "merged",
      needs_seal: false,
      run: "r-dates",
      created_ms: now - 3 * DAY,
      updated_ms: now - 2 * DAY,
    },
    {
      ...base,
      id: "p-cache",
      source: "scout",
      kind: "prototype",
      title: "Cache the rendered preview",
      why: "Opening a long note takes two seconds because the preview is rendered again every time.",
      prompt: "Try a cache for the rendered preview, keyed by the note's content.",
      hypothesis: "A cache makes the second opening of a long note at least five times faster.",
      measure: "Time to first paint of the preview, second opening, on the three longest notes.",
      size: "medium",
      level: 3,
      state: "failed",
      needs_seal: false,
      run: "r-cache",
      created_ms: now - 5 * DAY,
      updated_ms: now - 4 * DAY,
    },
    {
      ...base,
      id: "p-theme",
      source: "idea",
      kind: "feature",
      title: "A sepia reading theme",
      why: "An idea from the design notes.",
      prompt: "Add a sepia theme.",
      size: "medium",
      level: 2,
      state: "discarded",
      needs_seal: false,
      note: "You discarded this.",
      created_ms: now - 6 * DAY,
      updated_ms: now - 6 * DAY,
    },
    // Older work of the same kind as p-dates: the record names its runs among the last five of that kind of work.
    ...[
      { id: "p-older-7", title: "Keep the cursor in place after saving", state: "merged" as const, days: 5 },
      { id: "p-older-6", title: "Trim spaces from tag names", state: "merged" as const, days: 8 },
      { id: "p-older-5", title: "Stop the sidebar from jumping on resize", state: "merged" as const, days: 11 },
      { id: "p-older-4", title: "Remove the unused export helper", state: "declined" as const, days: 14 },
    ].map(({ id, title, state, days }) => ({
      ...base,
      id,
      source: "scout" as const,
      kind: "fix" as const,
      title,
      why: "Found while reading the code.",
      prompt: title,
      size: "small" as const,
      level: 1 as const,
      state,
      needs_seal: false,
      run: id.replace("p-", "r-"),
      created_ms: now - (days + 1) * DAY,
      updated_ms: now - days * DAY,
    })),
    // The local project.
    {
      ...base,
      project: "tide-table",
      id: "p-units",
      source: "person",
      kind: "feature",
      title: "Show the tide height in feet as well",
      why: "Your own idea.",
      prompt: "Show the height in metres and in feet.",
      size: "small",
      level: 1,
      state: "review",
      needs_seal: false,
      run: "r-units",
      created_ms: now - 7 * HOUR,
      updated_ms: now - 15 * MIN,
    },
  ];
}

function runs(now: number): FolioRun[] {
  const base = {
    project: "harbor-notes",
    mode: 2 as const,
    host: "github" as const,
    pr: null,
    provider: "pilot",
    agent_id: "codex",
    nudges: 0,
    tests: "",
    head: "",
    changed: [] as string[],
    summary: "",
    critic: { verdict: "" as const, findings: [] as string[] },
    note: "",
  };
  return [
    {
      ...base,
      id: "r-search",
      proposal: "p-search",
      state: "building",
      stage: "coding",
      branch: "folio/search-accents",
      thread: "thread-search",
      nudges: 2,
      journal: [
        { ts_ms: now - 41 * MIN, kind: "stage", text: "A clean copy of the project is ready." },
        { ts_ms: now - 40 * MIN, kind: "stage", text: "The coding agent has the order." },
        { ts_ms: now - 31 * MIN, kind: "answer", text: "It asked which locale decides the folding. Answer: none, fold by Unicode." },
        { ts_ms: now - 22 * MIN, kind: "nudge", text: "It stopped after the first file. Told it to finish the search index too." },
        { ts_ms: now - 9 * MIN, kind: "nudge", text: "It reported done without running the tests. Told it to run them." },
        { ts_ms: now - 4 * MIN, kind: "note", text: "Two of 48 tests fail; the agent is reading them." },
      ],
      started_ms: now - 41 * MIN,
      updated_ms: now - 4 * MIN,
    },
    {
      ...base,
      id: "r-paste",
      proposal: "p-paste",
      state: "review",
      stage: "review",
      branch: "folio/paste-names",
      pr: {
        number: 231,
        url: "https://github.com/example/harbor-notes/pull/231",
        draft: false,
        checks: "passing",
        checked: "4f0c2a9e1b7d",
        checks_url: "https://github.com/example/harbor-notes/actions/runs/9001",
      },
      thread: "thread-paste",
      nudges: 1,
      tests: "52 passed, 0 failed (2 new)",
      changed: ["src/editor/paste.ts", "src/editor/paste.test.ts", "src/files/names.ts"],
      summary:
        "A pasted picture is now saved under a name made of the note's title and a counter. A second picture no longer replaces the first. Two tests cover the counter.",
      critic: { verdict: "pass", findings: [] },
      journal: [
        { ts_ms: now - 2 * HOUR, kind: "stage", text: "The coding agent has the order." },
        { ts_ms: now - 80 * MIN, kind: "nudge", text: "Asked for a test of the second paste." },
        { ts_ms: now - 50 * MIN, kind: "judge", text: "The result matches the order." },
        { ts_ms: now - 40 * MIN, kind: "critic", text: "Nothing to object to." },
        { ts_ms: now - 35 * MIN, kind: "stage", text: "Pull request #231 is open for review." },
      ],
      started_ms: now - 2 * HOUR,
      updated_ms: now - 35 * MIN,
    },
    {
      ...base,
      id: "r-dates",
      proposal: "p-dates",
      state: "merged",
      stage: "done",
      branch: "folio/sort-by-day",
      pr: { number: 226, url: "https://github.com/example/harbor-notes/pull/226", draft: false, checks: "passing" },
      thread: "thread-dates",
      // Settled: an entry of the history; the backend sends no journal and no review facts for it.
      summary: "The list sorts by the date written in the note.",
      journal: [],
      started_ms: now - 2 * DAY - 2 * HOUR,
      updated_ms: now - 2 * DAY,
    },
    {
      ...base,
      id: "r-cache",
      proposal: "p-cache",
      state: "failed",
      stage: "judging",
      branch: "folio/preview-cache",
      thread: "thread-cache",
      nudges: 3,
      journal: [],
      note: "The second opening was 1.4 times faster, not five times. The hypothesis did not hold, so nothing was merged.",
      started_ms: now - 4 * DAY - 3 * HOUR,
      updated_ms: now - 4 * DAY,
    },
    // The older runs of the kind of work "fix, level 1"; r-older-6 was merged after the person changed it.
    ...[
      { id: "r-older-7", state: "merged" as const, days: 5, note: "" },
      { id: "r-older-6", state: "merged" as const, days: 8, note: "" },
      { id: "r-older-5", state: "merged" as const, days: 11, note: "" },
      { id: "r-older-4", state: "declined" as const, days: 14, note: "The helper is used by the print view, so nothing was removed." },
    ].map(({ id, state, days, note }) => ({
      ...base,
      id,
      proposal: id.replace("r-", "p-"),
      state,
      stage: "done" as const,
      branch: `folio/${id}`,
      thread: `thread-${id}`,
      journal: [],
      note,
      started_ms: now - days * DAY - HOUR,
      updated_ms: now - days * DAY,
    })),
    {
      ...base,
      project: "tide-table",
      id: "r-units",
      proposal: "p-units",
      state: "review",
      stage: "review",
      host: "local",
      branch: "folio/height-in-feet",
      thread: "thread-units",
      tests: "18 passed, 0 failed (1 new)",
      changed: ["tide/format.py", "tests/test_format.py"],
      summary: "The height is shown in metres and in feet. The rounding is tested.",
      critic: {
        verdict: "object",
        findings: ["The factor 3.28 is rounded too early. A height of 4.57 m shows as 14.9 ft instead of 15.0 ft."],
      },
      journal: [
        { ts_ms: now - 70 * MIN, kind: "stage", text: "The coding agent has the order." },
        { ts_ms: now - 20 * MIN, kind: "critic", text: "The factor is rounded too early." },
      ],
      started_ms: now - 70 * MIN,
      updated_ms: now - 15 * MIN,
    },
  ];
}

const CHECKS: FolioCheck[] = [
  {
    id: "c-tests",
    project: "harbor-notes",
    title: "The tests were run, not only written",
    command: "npm test -- --run",
    trigger: "every run that changes a file under src/",
    passes: 6,
    fails: 1,
    state: "active",
    origin: "run r-paste",
  },
  {
    id: "c-lock",
    project: "harbor-notes",
    title: "The lock file changes only with the package list",
    command: "git diff --stat main -- package-lock.json",
    trigger: "every run",
    passes: 9,
    fails: 0,
    state: "archived",
    origin: "run r-dates",
  },
];

function lessons(now: number): FolioLesson[] {
  return [
    {
      id: "l-1",
      project: "harbor-notes",
      text: "A speed claim needs the number before and after in the order itself, or the coding agent measures something else.",
      ts_ms: now - 4 * DAY,
      state: "active",
    },
    {
      id: "l-2",
      project: "harbor-notes",
      text: "This project's tests need the sample notes folder; a clean copy without it fails for the wrong reason.",
      ts_ms: now - 8 * DAY,
      state: "active",
    },
    {
      // Runs ended worse with it than without it: no coding agent reads it any more.
      id: "l-3",
      project: "harbor-notes",
      text: "Rewrite the parser from scratch before touching the export.",
      ts_ms: now - 2 * DAY,
      state: "archived",
    },
  ];
}

/**
 * What the assistant counted about its own work: one kind of work with enough
 * runs to compare, one with too few, and two sources, one of which rests.
 */
function record(now: number): FolioRecord[] {
  return [
    {
      project: "harbor-notes",
      cells: [
        {
          source: "scout",
          kind: "fix",
          level: 1,
          settled: 8,
          clean: 5,
          corrected: 2,
          closed: 0,
          failed: 0,
          declined: 1,
          nudges: 1,
          mastered: false,
          progress: { verdict: "better", settled: 8, needed: 8, recent: { clean: 3, of: 4 }, before: { clean: 2, of: 4 } },
          // The newest first; the page holds each of them, as the backend sends every run a kind of work names.
          last: [
            { id: "r-dates", outcome: "clean", at_ms: now - 2 * DAY },
            { id: "r-older-7", outcome: "clean", at_ms: now - 5 * DAY },
            { id: "r-older-6", outcome: "corrected", at_ms: now - 8 * DAY },
            { id: "r-older-5", outcome: "clean", at_ms: now - 11 * DAY },
            { id: "r-older-4", outcome: "declined", at_ms: now - 14 * DAY },
          ],
          standing: "",
        },
        {
          source: "scout",
          kind: "prototype",
          level: 3,
          settled: 1,
          clean: 0,
          corrected: 0,
          closed: 0,
          failed: 1,
          declined: 0,
          nudges: 3,
          mastered: false,
          progress: { verdict: "too_few", settled: 1, needed: 8, recent: null, before: null },
          last: [{ id: "r-cache", outcome: "failed", at_ms: now - 4 * DAY }],
          standing: "",
        },
      ],
      sources: [
        {
          source: "idea",
          proposed: 4,
          started: 1,
          declined: 0,
          discarded: 3,
          merged: 0,
          at_ms: now - 20 * MIN,
          rest: { since_ms: now - 2 * DAY, until_ms: now + 12 * DAY, declined: 0, discarded: 3 },
        },
        { source: "scout", proposed: 6, started: 5, declined: 1, discarded: 0, merged: 4, at_ms: now - 4 * MIN, rest: null },
      ],
      worth: { goals: [], cells: [] },
    },
    { project: "tide-table", cells: [], sources: [], worth: { goals: [], cells: [] } },
  ];
}

/** The goals it set itself: two open, one met and one missed in the history. */
function goals(now: number): FolioGoal[] {
  const base = {
    project: "harbor-notes",
    unit: "runs" as const,
    state: "open" as const,
    settled_ms: 0,
    trigger: { kind: "", runs: [], proposals: [] },
    prediction: null,
    guardrails: [],
    parents: [],
    reason: { code: "", guardrails: [], by: "" },
  };
  return [
    {
      ...base,
      id: "g-level",
      kind: "level",
      subject: "2",
      target: 3,
      span: 5,
      baseline: { counted: 5, value: 2 },
      progress: { counted: 2, value: 1 },
      opened_ms: now - 3 * DAY,
    },
    {
      ...base,
      id: "g-source",
      kind: "source",
      subject: "idea",
      target: 1,
      span: 4,
      unit: "proposals",
      baseline: { counted: 4, value: 3 },
      progress: { counted: 1, value: 1 },
      opened_ms: now - 2 * DAY,
    },
    {
      ...base,
      id: "g-nudges",
      kind: "nudges",
      subject: "",
      target: 1,
      span: 5,
      baseline: { counted: 5, value: 3 },
      state: "met",
      progress: { counted: 5, value: 1 },
      opened_ms: now - 9 * DAY,
      settled_ms: now - 4 * DAY,
    },
    {
      ...base,
      id: "g-first",
      kind: "level",
      subject: "1",
      target: 3,
      span: 5,
      baseline: { counted: 0, value: 0 },
      state: "missed",
      progress: { counted: 5, value: 2 },
      opened_ms: now - 20 * DAY,
      settled_ms: now - 10 * DAY,
    },
  ];
}

/**
 * A page in use: a GitHub project in mode 1 with three waiting proposals (one
 * an exploration with hypothesis, measure and objection), one run in work, one
 * in review, a merged and a failed run; and a local project with a run in review.
 */
export function workingOverview(now = Date.now()): FolioOverview {
  return {
    paused: false,
    investigations: [],
    capabilities: [],
    research_wait: "",
    first_visit: false,
    syncing: false,
    status: { at_ms: now - 12 * MIN, note: "", running: "Search finds notes with accents", seat: "pilot" },
    projects: [
      sampleProject(),
      sampleProject({
        key: "tide-table",
        name: "Tide Table",
        folder: "C:/code/tide-table",
        repo: "",
        host: "local",
        choice: "on",
        active: false,
        mode: 2,
        activity: { commits_14d: 1, threads_14d: 0, opened_days_ago: 9, score: 14 },
        level: { now: 1, settled: 0, merged: 0, clean: 0 },
        counts: { proposed: 0, running: 0, review: 1, merged: 0, failed: 0 },
      }),
      sampleProject({
        key: "kiln",
        name: "Kiln",
        folder: "C:/code/kiln",
        repo: "example/kiln",
        enabled: false,
        active: false,
        activity: { commits_14d: 0, threads_14d: 0, opened_days_ago: 31, score: 4 },
        level: { now: 1, settled: 0, merged: 0, clean: 0 },
        counts: { proposed: 0, running: 0, review: 0, merged: 0, failed: 0 },
      }),
    ],
    proposals: proposals(now),
    runs: runs(now),
    named_runs: [],
    checks: CHECKS,
    lessons: lessons(now),
    record: record(now),
    goals: goals(now),
    worth: { asking: true, question: null },
  };
}

/**
 * A week in which no work waits for review: the weekly question about a merged
 * change of Harbor Notes, and the person's answers so far (a kind of goal they
 * called not worth it twice in a row rests).
 */
export function worthOverview(now = Date.now()): FolioOverview {
  const data = workingOverview(now);
  // The backend never asks while a run waits for the person's review.
  data.runs = data.runs.filter((run) => run.state !== "review");
  data.record[0].worth = {
    goals: [
      { kind: "level", worth: 1, not_worth: 0, answered: 1, too_few: true, needed: 3, rest_until_ms: 0 },
      { kind: "nudges", worth: 0, not_worth: 2, answered: 2, too_few: true, needed: 3, rest_until_ms: now + 20 * DAY },
    ],
    // Answers on the same kind of work from another source and at another level come first: a detail shows only its own.
    cells: [
      { source: "issue", kind: "fix", level: 1, worth: 0, not_worth: 1, answered: 1, too_few: true, needed: 3 },
      { source: "scout", kind: "fix", level: 2, worth: 1, not_worth: 1, answered: 2, too_few: true, needed: 3 },
      { source: "scout", kind: "fix", level: 1, worth: 3, not_worth: 1, answered: 4, too_few: false, needed: 3 },
    ],
  };
  data.worth = {
    asking: true,
    question: {
      id: "run-r-dates",
      project: "harbor-notes",
      about: "run",
      ref: "r-dates",
      topic: "cell:scout/fix/1",
      facts: { kind: "fix", subject: "", target: 0, span: 0, state: "", title: "Sort notes by the day they were written" },
      finished_ms: now - 2 * DAY,
      asked_ms: now - 3 * HOUR,
      until_ms: now + 2 * DAY + 21 * HOUR,
      note_chars: 1000,
    },
  };
  return data;
}

/** The changes of the local run `r-units`. */
export function localDiff(): FolioDiff {
  return {
    files: [
      { path: "tide/format.py", status: "modified", additions: 6, deletions: 2 },
      { path: "tests/test_format.py", status: "added", additions: 9, deletions: 0 },
    ],
    patch: [
      "diff --git a/tide/format.py b/tide/format.py",
      "index 3f1c2aa..9b7e4d1 100644",
      "--- a/tide/format.py",
      "+++ b/tide/format.py",
      "@@ -12,9 +12,13 @@ def format_time(moment):",
      " ",
      " ",
      " def format_height(metres):",
      '-    """The height as text, in metres."""',
      '-    return f"{metres:.2f} m"',
      '+    """The height as text, in metres and in feet."""',
      "+    feet = round(metres * FEET_PER_METRE, 1)",
      '+    return f"{metres:.2f} m ({feet:.1f} ft)"',
      "+",
      "+",
      "+FEET_PER_METRE = 3.28",
      " ",
      " ",
      " def format_row(row):",
      "diff --git a/tests/test_format.py b/tests/test_format.py",
      "new file mode 100644",
      "index 0000000..5d2a8c3",
      "--- /dev/null",
      "+++ b/tests/test_format.py",
      "@@ -0,0 +1,9 @@",
      "+from tide.format import format_height",
      "+",
      "+",
      "+def test_height_is_shown_in_both_units():",
      '+    assert format_height(1.0) == "1.00 m (3.3 ft)"',
      "+",
      "+",
      "+def test_height_rounds_to_one_decimal():",
      '+    assert format_height(2.5) == "2.50 m (8.2 ft)"',
      "",
    ].join("\n"),
    truncated: false,
    base: "3f1c2aa89102",
    head: "9b7e4d1c4401",
    commits: [
      {
        sha: "9b7e4d1c44019b7e4d1c44019b7e4d1c44019b7e",
        short_sha: "9b7e4d1",
        subject: "feat(tide): display height in metres and feet",
        author: "Tide Agent",
        ts_ms: Date.now() - 18 * MIN,
      },
      {
        sha: "5d2a8c3a11025d2a8c3a11025d2a8c3a11025d2a",
        short_sha: "5d2a8c3",
        subject: "test(tide): cover unit formatting",
        author: "Tide Agent",
        ts_ms: Date.now() - 12 * MIN,
      },
    ],
  };
}
