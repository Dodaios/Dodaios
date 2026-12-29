/**
 * How close the assistant's predictions come to its results, as one section
 * of rows on the project's page (#2353): the one sentence over every kind of
 * goal, a row per kind with what its predictions expected against what came in
 * counts, and the line of its goals over time, which is rows too. With no goal
 * the page says nothing about it; with too few it says so, with the number.
 * Every number is a count: never a percentage, never a chart.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

import { FolioView } from "@/views/FolioView";
import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import type { FolioOverview } from "@/lib/folioApi";
import { normalizeCalibration, type FolioCalibration, type FolioCalibrationKind, type FolioLineGoal } from "@/lib/folioCalibration";
import { useEventStore } from "@/store/events";
import { CALIBRATION_ALL, CALIBRATION_LINE, CalibrationDetail, CalibrationSection, calibrationHolds, calibrationKind } from "@/views/folio/Calibration";
import { lineKey } from "@/views/folio/GoalLine";
import { workingOverview } from "@/views/folio/testFixtures";

const DAY = 86_400_000;
const LOCALES = ["en", "de", "es", "pt", "zh"] as const;

/** The time the test starts at, read once, so the order of the rows never rests on chance. */
let start: number;

function kindOf(over: Partial<FolioCalibrationKind> & Pick<FolioCalibrationKind, "kind">): FolioCalibrationKind {
  return {
    metric: "clean_runs",
    unit: "runs",
    goals: 9,
    predicted: 27,
    reached: 20,
    span: 45,
    right: 3,
    too_few: false,
    verdict: "too_much",
    at_ms: start - DAY,
    ...over,
  };
}

function goalOf(over: Partial<FolioLineGoal> & Pick<FolioLineGoal, "id">): FolioLineGoal {
  const goal: Omit<FolioLineGoal, "at_ms"> = {
    kind: "level",
    subject: "1",
    metric: "clean_runs",
    target: 3,
    span: 5,
    unit: "runs",
    state: "met",
    cause: "",
    opened_ms: start - 10 * DAY,
    settled_ms: start - 6 * DAY,
    predicted: 3,
    counted: 5,
    value: 3,
    scored: true,
    right: true,
    window: [],
    parents: [],
    children: [],
    lessons: [],
    ...over,
  };
  // The time its row shows, as the backend sends it: when it was judged, or opened while open.
  return { ...goal, at_ms: over.at_ms ?? (goal.state !== "open" && goal.settled_ms ? goal.settled_ms : goal.opened_ms) };
}

/** Three goals in a row: the first led to the second, which led to the third, which is open. */
function line(): FolioLineGoal[] {
  return [
    goalOf({
      id: "g-3",
      state: "open",
      opened_ms: start - 2 * DAY,
      settled_ms: 0,
      predicted: 4,
      counted: 2,
      value: 1,
      scored: false,
      right: null,
      parents: [{ kind: "goal", id: "g-2" }],
    }),
    goalOf({
      id: "g-2",
      kind: "level",
      state: "missed",
      opened_ms: start - 6 * DAY,
      settled_ms: start - 3 * DAY,
      predicted: 4,
      value: 2,
      right: false,
      window: [
        { id: "r-dates", type: "run", title: "Dates read in every locale", outcome: "clean", run: "r-dates", at_ms: start - 5 * DAY },
        { id: "r-cache", type: "run", title: "Cache the note index", outcome: "failed", run: "r-cache", at_ms: start - 4 * DAY },
        { id: "r-gone", type: "run", title: "A run the page no longer holds", outcome: "corrected", run: "r-gone", at_ms: start - 4 * DAY },
      ],
      parents: [
        { kind: "goal", id: "g-1" },
        { kind: "lesson", id: "l-1" },
      ],
      children: ["g-3"],
      lessons: [{ id: "l-2", text: "This project's tests need the sample notes folder.", ts_ms: start - 4 * DAY }],
    }),
    goalOf({
      id: "g-1",
      kind: "source",
      subject: "scout",
      metric: "bad_proposals",
      unit: "proposals",
      state: "superseded",
      cause: "surroundings",
      opened_ms: start - 12 * DAY,
      settled_ms: start - 7 * DAY,
      scored: false,
      right: null,
      window: [{ id: "p-theme", type: "proposal", title: "Theme follows the system", outcome: "declined", run: "", at_ms: start - 8 * DAY }],
      children: ["g-2"],
    }),
  ];
}

/** Enough goals of two kinds to say something, too few of a third, and enough to compare over time. */
function enough(): FolioCalibration {
  return {
    project: "harbor-notes",
    needed: 8,
    kinds: [
      kindOf({ kind: "level" }),
      kindOf({ kind: "source", metric: "bad_proposals", unit: "proposals", goals: 8, predicted: 4, reached: 4, span: 40, right: 6, verdict: "right" }),
      kindOf({ kind: "nudges", metric: "median_nudges", goals: 3, predicted: 4.5, reached: 3, span: 15, right: 2, too_few: true, verdict: "too_few" }),
    ],
    over_time: { goals: 41, needed: 40, half: 20, too_few: false, first: { goals: 20, right: 6 }, latest: { goals: 20, right: 11 }, verdict: "closer", at_ms: start - DAY },
    line: line(),
  };
}

/** Three goals judged, all of one kind: too few for anything. */
function tooFew(): FolioCalibration {
  return {
    project: "harbor-notes",
    needed: 8,
    kinds: [kindOf({ kind: "level", goals: 3, predicted: 9, reached: 7, span: 15, right: 1, too_few: true, verdict: "too_few" })],
    over_time: { goals: 3, needed: 40, half: 20, too_few: true, first: null, latest: null, verdict: "too_few", at_ms: start - DAY },
    line: line(),
  };
}

/** Every text on the screen and in every label, for checks that no word is left out. */
function everything(): string {
  const labels = [...document.body.querySelectorAll("[title], [aria-label], [placeholder]")].map((element) =>
    ["title", "aria-label", "placeholder"].map((name) => element.getAttribute(name) ?? "").join(" "),
  );
  return [document.body.textContent ?? "", ...labels].join("\n");
}

/** A catalog key or a placeholder that reached the screen unresolved. */
function unresolved(): string[] {
  return [...everything().matchAll(/\bfolio\.[a-z0-9_]+(?:\.[a-z0-9_]+)*|\{[a-z_]+\}/g)].map((match) => match[0]);
}

const rows = (group: HTMLElement, testid = "folio-calibration-row") => within(group).getAllByTestId(testid);
const titles = (group: HTMLElement, testid = "folio-calibration-row") =>
  rows(group, testid).map((row) => within(row).getByTestId("folio-row-title").textContent?.replace(/^[^:]+: /, ""));
const facts = (row: HTMLElement) => within(row).queryByTestId("folio-row-facts")?.textContent ?? "";
/** The time a row's line ends with, without the " · " that joins it to the facts. */
const when = (row: HTMLElement) => (within(row).getByTestId("folio-row-when").textContent ?? "").replace(/^ · /, "");

beforeAll(async () => {
  setUiLanguage("en");
  await loadLocaleChunk("folio");
});

beforeEach(() => {
  start = Date.now();
  useEventStore.setState({ assistantName: "Nova" });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("the section", () => {
  it("says nothing while the project has no goal", () => {
    const { container, rerender } = render(<CalibrationSection part={undefined} locale="en" onOpen={() => {}} />);
    expect(container.innerHTML).toBe("");
    rerender(<CalibrationSection part={{ ...tooFew(), kinds: [], line: [] }} locale="en" onOpen={() => {}} />);
    expect(container.innerHTML).toBe("");
    expect(calibrationHolds(undefined, CALIBRATION_ALL)).toBe(false);
    expect(calibrationHolds({ ...tooFew(), line: [] }, CALIBRATION_ALL)).toBe(false);
  });

  it("with too few goals says so, with the number, and compares nothing yet", () => {
    render(<CalibrationSection part={tooFew()} locale="en" onOpen={() => {}} />);
    const group = screen.getByTestId("folio-group-calibration");
    expect(within(group).getByRole("heading").textContent).toBe("Predictions");
    expect(titles(group)).toEqual(["Too few goals to say yet.", "Goals to reach the next level", "Goals over time"]);
    const [sentence, level, goals] = rows(group);
    expect(facts(sentence)).toBe("Too few goals to compare · 3 of 40 goals");
    expect(facts(level)).toBe("Too few goals to say · 3 of 8 goals");
    // Too few to say means no sum is said either: no claim rests on three goals.
    expect(facts(level)).not.toContain("Expected");
    expect(facts(goals)).toBe("3 goals");
    expect(everything()).not.toContain("%");
  });

  it("with enough goals says the one sentence, and each kind's predictions against its results in counts", () => {
    const opened: string[] = [];
    render(<CalibrationSection part={enough()} locale="en" onOpen={(key) => opened.push(key)} />);
    const group = screen.getByTestId("folio-group-calibration");
    expect(titles(group)).toEqual([
      "Nova expects too much of goals to reach the next level and is right about goals to propose better work.",
      "Goals to reach the next level",
      "Goals to propose better work",
      "Goals to need fewer follow-up orders",
      "Goals over time",
    ]);
    const [sentence, level, source, nudges, goals] = rows(group);
    expect(facts(sentence)).toBe("First 20: 6 of 20 right · latest 20: 11 of 20 right");
    expect(facts(level)).toBe("Expected 27 of 45 · reached 20 of 45 · 9 goals");
    expect(facts(source)).toBe("Expected 4 of 40 · reached 4 of 40 · 8 goals");
    // Below eight goals a kind still says it has too few, whatever the others say.
    expect(facts(nudges)).toBe("Too few goals to say · 3 of 8 goals");
    expect(facts(goals)).toBe("3 goals");
    // The state of a row is in words for a screen reader, as the icon says it to the eye.
    expect(within(level).getByTestId("folio-row-title").textContent).toBe("Expects too much: Goals to reach the next level");
    expect(within(sentence).getByTestId("folio-row-title").textContent).toMatch(/^Closer than at first: /);
    expect(within(sentence).getByTestId("folio-row-when").textContent).toMatch(/updated/);
    for (const row of rows(group)) fireEvent.click(row);
    expect(opened).toEqual([CALIBRATION_ALL, calibrationKind("level"), calibrationKind("source"), calibrationKind("nudges"), CALIBRATION_LINE]);
    expect(everything()).not.toContain("%");
    // No chart: rows in a list, nothing drawn.
    expect(document.querySelector("svg:not([aria-hidden='true']), canvas")).toBeNull();
  });

  it("stands the newest first by the time each row shows", () => {
    const part = enough();
    part.kinds = [
      kindOf({ kind: "level", at_ms: start - 5 * DAY }),
      kindOf({ kind: "source", metric: "bad_proposals", unit: "proposals", verdict: "right", at_ms: start - DAY }),
      kindOf({ kind: "nudges", metric: "median_nudges", at_ms: start - 3 * DAY }),
    ];
    part.over_time = { ...part.over_time, at_ms: start - DAY };
    part.line = [...line(), goalOf({ id: "g-4", state: "open", opened_ms: start - 12 * 3_600_000, settled_ms: 0, scored: false, right: null })];
    render(<CalibrationSection part={part} locale="en" onOpen={() => {}} />);
    const group = screen.getByTestId("folio-group-calibration");
    // A tie keeps the sentence first; every other row stands where its time says.
    expect(rows(group).map((row) => row.dataset.key)).toEqual([
      CALIBRATION_LINE,
      CALIBRATION_ALL,
      calibrationKind("source"),
      calibrationKind("nudges"),
      calibrationKind("level"),
    ]);
    expect(rows(group).map(when)).toEqual([
      "updated 12 hours ago",
      "updated yesterday",
      "updated yesterday",
      "updated 3 days ago",
      "updated 5 days ago",
    ]);
  });

  it("counts one goal as one goal", () => {
    const part = tooFew();
    part.kinds = [kindOf({ kind: "level", goals: 1, predicted: 3, reached: 2, span: 5, right: 0, too_few: true, verdict: "too_few" })];
    part.line = [line()[0]];
    render(<CalibrationSection part={part} locale="en" onOpen={() => {}} />);
    const goals = rows(screen.getByTestId("folio-group-calibration")).find((row) => row.dataset.key === CALIBRATION_LINE)!;
    expect(facts(goals)).toBe("1 goal");
    cleanup();
    render(<CalibrationDetail part={part} openKey={CALIBRATION_LINE} locale="en" links={{ onOpenKey: () => {}, canOpenRun: () => true, onOpenRun: () => {}, lessons: new Map() }} />);
    expect(screen.getByTestId("folio-calibration-line").textContent).toContain("Predictions · 1 goal");
    expect(everything()).not.toMatch(/\b1 goals\b/);
  });

  it("says a kind that expects too little, and the trend the other way", () => {
    const part = enough();
    part.kinds = [kindOf({ kind: "level", predicted: 12, reached: 20, verdict: "too_little" })];
    part.over_time = { ...part.over_time, first: { goals: 20, right: 11 }, latest: { goals: 20, right: 6 }, verdict: "further" };
    render(<CalibrationSection part={part} locale="en" onOpen={() => {}} />);
    const [sentence] = rows(screen.getByTestId("folio-group-calibration"));
    expect(within(sentence).getByTestId("folio-row-title").textContent).toBe(
      "Further off than at first: Nova expects too little of goals to reach the next level.",
    );
  });
});

describe("what a row opens", () => {
  const links = () => ({
    onOpenKey: vi.fn(),
    canOpenRun: (id: string) => id !== "r-gone",
    onOpenRun: vi.fn(),
    lessons: new Map([["l-1", "A speed claim needs the number before and after."]]),
  });

  it("the sentence: the first twenty goals against the latest twenty, in counts", () => {
    render(<CalibrationDetail part={enough()} openKey={CALIBRATION_ALL} locale="en" links={links()} />);
    const detail = screen.getByTestId("folio-calibration-all");
    expect(detail.dataset.verdict).toBe("closer");
    expect(screen.getByTestId("folio-calibration-trend").textContent).toBe("Closer than at first");
    expect(screen.getByTestId("folio-calibration-halves").textContent).toBe(
      "Of the first 20 goals, 6 predictions were right.Of the latest 20 goals, 11 predictions were right.",
    );
    expect(detail.textContent).toContain("The first 20 goals against the latest 20");
    cleanup();
    render(<CalibrationDetail part={tooFew()} openKey={CALIBRATION_ALL} locale="en" links={links()} />);
    expect(screen.getByTestId("folio-calibration-halves").textContent).toBe("Too few goals to compare: 3 of 40 judged.");
  });

  it("a kind: its sums in its own words, how many were right, and its goals as rows", () => {
    const own = links();
    render(<CalibrationDetail part={enough()} openKey={calibrationKind("level")} locale="en" links={own} />);
    const detail = screen.getByTestId("folio-calibration-kind");
    expect(detail.dataset.verdict).toBe("too_much");
    expect(screen.getByTestId("folio-calibration-verdict").textContent).toBe("Nova expects too much of goals to reach the next level.");
    expect(screen.getByTestId("folio-calibration-sums").textContent).toBe(
      "Expected 27 of 45 runs to merge unchanged; 20 of 45 did.3 of 9 predictions were right.",
    );
    const goals = screen.getByTestId("folio-calibration-goals");
    expect(titles(goals, "folio-line-link")).toEqual(["Reach level 2", "Reach level 2"]);
    fireEvent.click(rows(goals, "folio-line-link")[1]);
    expect(own.onOpenKey).toHaveBeenCalledWith(lineKey("g-2"));
    cleanup();
    render(<CalibrationDetail part={enough()} openKey={calibrationKind("nudges")} locale="en" links={links()} />);
    expect(screen.getByTestId("folio-calibration-verdict").textContent).toBe("Too few goals to say");
    expect(screen.getByTestId("folio-calibration-sums").textContent).toContain("Too few goals to say: 3 of 8 judged.");
    expect(screen.getByTestId("folio-calibration-sums").textContent).toContain("Expected 4.5 follow-up orders, each goal's median added up; 3 came.");
  });

  it("the line: every goal as a row, the newest first, six until the person asks for all", () => {
    const part = enough();
    const many = Array.from({ length: 8 }, (_, n) => goalOf({ id: `g-${10 + n}`, opened_ms: start - n * DAY, settled_ms: start - n * DAY + 1 }));
    part.line = many;
    render(<CalibrationDetail part={part} openKey={CALIBRATION_LINE} locale="en" links={links()} />);
    const goals = screen.getByTestId("folio-calibration-line-goals");
    expect(rows(goals, "folio-line-link")).toHaveLength(6);
    expect(facts(rows(goals, "folio-line-link")[0])).toBe("Met · Expected 3 of 5 · reached 3 of 5");
    const more = within(goals).getByTestId("folio-view-all");
    expect(more.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(more);
    expect(rows(goals, "folio-line-link").map((row) => row.dataset.key)).toEqual(many.map((goal) => lineKey(goal.id)));
  });

  it("a goal: what it expected and reached, its runs, what it came from, what came from it, and the lessons of its time", () => {
    const own = links();
    render(<CalibrationDetail part={enough()} openKey={lineKey("g-2")} locale="en" links={own} />);
    const detail = screen.getByTestId("folio-line-goal");
    expect(detail.dataset.state).toBe("missed");
    expect(screen.getByTestId("folio-line-goal-state").textContent).toBe("Missed · Prediction off");
    expect(screen.getByTestId("folio-line-goal-bet").textContent).toBe("Expected 4 of 5 · reached 2 of 5");
    // Its runs, the newest first; a run the page holds opens, one it does not only says how it ended.
    const window = screen.getByTestId("folio-line-window");
    expect(within(window).getByRole("heading").textContent).toBe("Its runs");
    expect(titles(window, "folio-line-item")).toEqual(["A run the page no longer holds", "Cache the note index", "Dates read in every locale"]);
    const [gone, cache, dates] = rows(window, "folio-line-item");
    expect(gone.tagName).toBe("DIV");
    expect(facts(dates)).toBe("Merged unchanged");
    expect(facts(cache)).toBe("Failed");
    fireEvent.click(cache);
    expect(own.onOpenRun).toHaveBeenCalledWith("r-cache");
    // Where it came from: the goal before it and the lesson it rests on, each opening its own row.
    const from = screen.getByTestId("folio-line-from");
    expect(titles(from, "folio-line-link")).toEqual(["Propose better work", "A speed claim needs the number before and after."]);
    fireEvent.click(rows(from, "folio-line-link")[0]);
    expect(own.onOpenKey).toHaveBeenLastCalledWith(lineKey("g-1"));
    fireEvent.click(rows(from, "folio-line-link")[1]);
    expect(own.onOpenKey).toHaveBeenLastCalledWith("lesson:l-1");
    // What came from it.
    const to = screen.getByTestId("folio-line-to");
    expect(titles(to, "folio-line-link")).toEqual(["Reach level 2"]);
    expect(facts(rows(to, "folio-line-link")[0])).toBe("Expected 4 of 5 · 2 of 5 so far");
    fireEvent.click(rows(to, "folio-line-link")[0]);
    expect(own.onOpenKey).toHaveBeenLastCalledWith(lineKey("g-3"));
    // A lesson the list holds no row of is said, not linked.
    const lessons = screen.getByTestId("folio-line-lessons");
    expect(titles(lessons, "folio-line-lesson")).toEqual(["This project's tests need the sample notes folder."]);
    expect(rows(lessons, "folio-line-lesson")[0].tagName).toBe("DIV");
    expect(everything()).not.toContain("%");
  });

  it("a goal that does not count says why", () => {
    render(<CalibrationDetail part={enough()} openKey={lineKey("g-1")} locale="en" links={links()} />);
    expect(screen.getByTestId("folio-line-goal-state").textContent).toBe("Replaced · Not counted: the surroundings broke");
    // A proposal goal counts proposals; one that never became a run opens nothing.
    const window = screen.getByTestId("folio-line-window");
    expect(within(window).getByRole("heading").textContent).toBe("Its proposals");
    expect(within(window).getByTestId("folio-line-item").tagName).toBe("DIV");
    expect(facts(within(window).getByTestId("folio-line-item"))).toBe("Declined by the agent");
    cleanup();
    const part = enough();
    part.line = [goalOf({ id: "g-9", state: "given_up", predicted: null, scored: false, right: null })];
    render(<CalibrationDetail part={part} openKey={lineKey("g-9")} locale="en" links={links()} />);
    expect(screen.getByTestId("folio-line-goal-state").textContent).toBe("Given up · Not counted: nothing was measured to the end");
    expect(screen.getByTestId("folio-line-goal-bet").textContent).toBe("Too few to predict · reached 3 of 5");
  });

  it("a goal measured to the end without a prediction says it had too few to predict, not that nothing was measured", () => {
    for (const state of ["met", "missed", "met_at_a_cost"]) {
      const part = enough();
      part.line = [goalOf({ id: "g-new", state, predicted: null, scored: false, right: null })];
      render(<CalibrationDetail part={part} openKey={lineKey("g-new")} locale="en" links={links()} />);
      const said = screen.getByTestId("folio-line-goal-state").textContent ?? "";
      expect(said, state).toMatch(/ · Not counted: it had too few to predict$/);
      expect(said, state).not.toContain("nothing was measured");
      expect(screen.getByTestId("folio-line-goal-bet").textContent).toBe("Too few to predict · reached 3 of 5");
      cleanup();
    }
    // Missed because the surroundings broke says that, whatever else it lacked.
    const part = enough();
    part.line = [goalOf({ id: "g-env", state: "missed", cause: "surroundings", predicted: null, scored: false, right: null })];
    render(<CalibrationDetail part={part} openKey={lineKey("g-env")} locale="en" links={links()} />);
    expect(screen.getByTestId("folio-line-goal-state").textContent).toBe("Missed · Not counted: the surroundings broke");
  });

  it("every list of goals stands the newest first by the time its rows show", () => {
    // Two goals open at once: the one opened first was judged last.
    const part = enough();
    part.line = [
      goalOf({ id: "g-open", state: "open", opened_ms: start - 3 * DAY, settled_ms: 0, scored: false, right: null, parents: [{ kind: "goal", id: "g-root" }] }),
      goalOf({ id: "g-long", opened_ms: start - 10 * DAY, settled_ms: start - DAY, parents: [{ kind: "goal", id: "g-root" }] }),
      goalOf({ id: "g-short", opened_ms: start - 8 * DAY, settled_ms: start - 7 * DAY, parents: [{ kind: "goal", id: "g-root" }] }),
      goalOf({ id: "g-root", opened_ms: start - 20 * DAY, settled_ms: start - 12 * DAY, children: ["g-short", "g-long", "g-open"] }),
    ];
    const newest = ["g-long", "g-open", "g-short", "g-root"].map(lineKey);
    const whens = (group: HTMLElement) => rows(group, "folio-line-link").map(when);
    render(<CalibrationDetail part={part} openKey={CALIBRATION_LINE} locale="en" links={links()} />);
    const all = screen.getByTestId("folio-calibration-line-goals");
    expect(rows(all, "folio-line-link").map((row) => row.dataset.key)).toEqual(newest);
    expect(whens(all)).toEqual(["updated yesterday", "created 3 days ago", "updated 7 days ago", "updated 12 days ago"]);
    cleanup();
    render(<CalibrationDetail part={part} openKey={calibrationKind("level")} locale="en" links={links()} />);
    const own = screen.getByTestId("folio-calibration-goals");
    expect(rows(own, "folio-line-link").map((row) => row.dataset.key)).toEqual(newest);
    cleanup();
    render(<CalibrationDetail part={part} openKey={lineKey("g-root")} locale="en" links={links()} />);
    const to = screen.getByTestId("folio-line-to");
    expect(rows(to, "folio-line-link").map((row) => row.dataset.key)).toEqual(newest.slice(0, 3));
    expect(whens(to)).toEqual(["updated yesterday", "created 3 days ago", "updated 7 days ago"]);
  });

  it("a goal's own runs stand the newest first by the time each row shows", () => {
    // The window as it was counted, the oldest first; its first run was written again later.
    const part = enough();
    part.line = [
      goalOf({
        id: "g-kept",
        window: [
          { id: "r-first", type: "run", title: "First counted", outcome: "clean", run: "r-first", at_ms: start - DAY },
          { id: "r-second", type: "run", title: "Second counted", outcome: "clean", run: "r-second", at_ms: start - 9 * DAY },
          { id: "r-third", type: "run", title: "Third counted", outcome: "failed", run: "r-third", at_ms: start - 8 * DAY },
          { id: "r-tied", type: "run", title: "Fourth counted", outcome: "clean", run: "r-tied", at_ms: start - 8 * DAY },
        ],
      }),
    ];
    render(<CalibrationDetail part={part} openKey={lineKey("g-kept")} locale="en" links={links()} />);
    const window = screen.getByTestId("folio-line-window");
    expect(titles(window, "folio-line-item")).toEqual(["First counted", "Fourth counted", "Third counted", "Second counted"]);
    expect(rows(window, "folio-line-item").map(when)).toEqual(["updated yesterday", "updated 8 days ago", "updated 8 days ago", "updated 9 days ago"]);
  });

  it("an answer without the time a row shows reads it the way the backend orders by", () => {
    const part = normalizeCalibration({
      line: [
        { id: "g-open", state: "open", opened_ms: 300, settled_ms: 0 },
        { id: "g-ended", state: "met", opened_ms: 100, settled_ms: 900 },
        { id: "g-sent", state: "met", opened_ms: 100, settled_ms: 900, at_ms: 950 },
      ],
    });
    expect(part.line.map((goal) => goal.at_ms)).toEqual([300, 900, 950]);
  });

  it("a key the calibration does not hold opens nothing", () => {
    const { container } = render(<CalibrationDetail part={enough()} openKey={lineKey("g-missing")} locale="en" links={links()} />);
    expect(container.innerHTML).toBe("");
    expect(calibrationHolds(enough(), lineKey("g-missing"))).toBe(false);
    expect(calibrationHolds(enough(), calibrationKind("other"))).toBe(false);
    expect(calibrationHolds(enough(), lineKey("g-2"))).toBe(true);
  });
});

describe("in every language", () => {
  afterEach(async () => {
    setUiLanguage("en");
    await loadLocaleChunk("folio");
  });

  const ONE_GOAL: Record<(typeof LOCALES)[number], string> = { en: "1 goal", de: "1 Ziel", es: "1 meta", pt: "1 meta", zh: "1 个目标" };

  it.each(LOCALES)("%s: one goal is said in the singular", async (language) => {
    setUiLanguage(language);
    await loadLocaleChunk("folio");
    render(<CalibrationSection part={{ ...tooFew(), line: [line()[0]] }} locale={language} onOpen={() => {}} />);
    const goals = rows(screen.getByTestId("folio-group-calibration")).find((row) => row.dataset.key === CALIBRATION_LINE)!;
    expect(facts(goals)).toBe(ONE_GOAL[language]);
  });

  it.each(LOCALES)("%s: every row and every detail is in words, without a percentage", async (language) => {
    setUiLanguage(language);
    await loadLocaleChunk("folio");
    const links = { onOpenKey: () => {}, canOpenRun: () => true, onOpenRun: () => {}, lessons: new Map([["l-1", "Lesson"]]) };
    for (const part of [tooFew(), enough()]) {
      const keys = [CALIBRATION_ALL, CALIBRATION_LINE, ...part.kinds.map((row) => calibrationKind(row.kind)), ...part.line.map((goal) => lineKey(goal.id))];
      render(<CalibrationSection part={part} locale={language} onOpen={() => {}} />);
      expect(unresolved()).toEqual([]);
      cleanup();
      for (const key of keys) {
        render(<CalibrationDetail part={part} openKey={key} locale={language} links={links} />);
        expect(unresolved(), key).toEqual([]);
        expect(everything(), key).not.toContain("%");
        cleanup();
      }
    }
  });
});

describe("what the backend sends", () => {
  it("is read whole, and a verdict the page has no words for reads as too few", () => {
    const part = normalizeCalibration({
      project: "harbor-notes",
      needed: 8,
      kinds: [
        { kind: "level", goals: 9, predicted: 27, reached: 20, span: 45, verdict: "too_much", too_few: false },
        { kind: "source", goals: 9, verdict: "very_sure", too_few: false },
        { kind: "nudges", goals: 0, verdict: "right" },
      ],
      over_time: { goals: 41, verdict: "closer" },
      line: [{ id: "g-1", predicted: "3", scored: true, right: true, parents: [{ kind: "lesson", id: "l-1" }, { id: "" }] }, { id: "" }],
    });
    expect(part.kinds.map((row) => [row.kind, row.verdict])).toEqual([
      ["level", "too_much"],
      ["source", "too_few"],
    ]);
    // Without both halves nothing is compared, whatever the verdict says.
    expect(part.over_time.verdict).toBe("too_few");
    expect(part.over_time.first).toBeNull();
    expect(part.line).toHaveLength(1);
    expect(part.line[0].predicted).toBeNull();
    expect(part.line[0].parents).toEqual([{ kind: "lesson", id: "l-1" }]);
    expect(normalizeCalibration(undefined)).toEqual({
      project: "",
      needed: 0,
      kinds: [],
      over_time: { goals: 0, needed: 0, half: 0, too_few: true, first: null, latest: null, verdict: "too_few", at_ms: 0 },
      line: [],
    });
  });
});

describe("on the project's page", () => {
  let state: FolioOverview;

  function renderPage() {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const json = (payload: unknown, status = 200) => new Response(JSON.stringify(payload), { status });
        return String(input) === "/api/folio" ? json(state) : json({ detail: "Not found" }, 404);
      }),
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
      <QueryClientProvider client={client}>
        <FolioView />
      </QueryClientProvider>,
    );
  }

  beforeEach(() => {
    state = workingOverview(start);
    useEventStore.setState({ activeSection: "folio", toasts: [], assistantName: "Nova" });
  });

  it("stands after the list once the project has a goal, and not before", async () => {
    renderPage();
    await screen.findByTestId("folio-project");
    expect(screen.queryByTestId("folio-calibration")).toBeNull();
    cleanup();
    state = { ...workingOverview(start), calibration: [enough()] };
    renderPage();
    await screen.findByTestId("folio-project");
    const section = screen.getByTestId("folio-calibration");
    expect(screen.getByTestId("folio-inbox").compareDocumentPosition(section) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // Another project's calibration is not this one's.
    fireEvent.click(screen.getAllByTestId("folio-tab").find((tab) => tab.dataset.project === "tide-table")!);
    expect(screen.queryByTestId("folio-calibration")).toBeNull();
  });

  it("opens each row over the list, from a kind to a goal to the run it counted, and back", async () => {
    state = { ...workingOverview(start), calibration: [enough()] };
    renderPage();
    await screen.findByTestId("folio-project");
    const row = (key: string) =>
      screen.getAllByTestId("folio-calibration-row").find((found) => found.dataset.key === key)!;
    fireEvent.click(row(calibrationKind("level")));
    const pane = screen.getByTestId("folio-pane");
    expect(within(pane).getByTestId("folio-calibration-kind").dataset.kind).toBe("level");
    fireEvent.click(within(pane).getAllByTestId("folio-line-link").find((link) => link.dataset.key === lineKey("g-2"))!);
    expect(within(screen.getByTestId("folio-pane")).getByTestId("folio-line-goal").dataset.goal).toBe("g-2");
    // The lesson it came from opens the lesson's own row of what it learned.
    fireEvent.click(within(screen.getByTestId("folio-line-from")).getAllByTestId("folio-line-link").find((link) => link.dataset.key === "lesson:l-1")!);
    expect(screen.getByTestId("folio-pane").textContent).toContain("A speed claim needs the number before and after");
    expect(screen.queryByTestId("folio-line-goal")).toBeNull();
    fireEvent.click(screen.getByTestId("folio-back"));
    // From the line to a goal, and from the goal to a run it counted: the run's own entry of the history.
    fireEvent.click(row(CALIBRATION_LINE));
    fireEvent.click(within(screen.getByTestId("folio-calibration-line-goals")).getAllByTestId("folio-line-link")[1]);
    const cache = within(screen.getByTestId("folio-line-window")).getAllByTestId("folio-line-item").find((item) => item.dataset.key === "run:r-cache")!;
    expect(cache.tagName).toBe("BUTTON");
    fireEvent.click(cache);
    expect(screen.getByTestId("folio-pane").textContent).toContain("The second opening was 1.4 times faster");
    expect(screen.queryByTestId("folio-line-goal")).toBeNull();
    fireEvent.click(screen.getByTestId("folio-back"));
    // Back on the list from a row of the section, that row has the focus again.
    fireEvent.click(row(CALIBRATION_LINE));
    fireEvent.click(screen.getByTestId("folio-back"));
    expect(document.activeElement).toBe(row(CALIBRATION_LINE));
  });
});
