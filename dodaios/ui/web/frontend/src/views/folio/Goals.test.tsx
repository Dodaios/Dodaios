/**
 * A goal read as a bet, in rows: an open goal says why it exists, what it
 * expected, each place of its window and what counts toward it now; every way
 * a goal can end says how, beside what it expected, with the cause of a miss
 * ("not examined" when the backend examined none) and what followed. A goal from before the bet shows
 * what it has, a goal with no baseline says so, and the person's controls
 * (pin, lock, "not this one" with a reason) sit on the entry, without a dialog.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import type { FolioActions } from "@/hooks/useFolio";
import type { FolioGoal } from "@/lib/folioApi";
import { useEventStore } from "@/store/events";
import { GoalDetail, countsToward, framedCell, framingGoal, goalIcon } from "./Goals";
import { workingOverview } from "./testFixtures";
import { projectPage, type ProjectPage } from "./words";

const NOW = Date.UTC(2026, 11, 8, 12);
const DAY = 86_400_000;

let page: ProjectPage;
let sent: { url: string; method: string; body: unknown }[];
let opened: string[];

/** Actions that run what they are given, as `useFolioActions` does, and keep the last failure. */
function actions(): FolioActions {
  const errors: Record<string, string> = {};
  return {
    run: async (key, action) => {
      try {
        await action();
        return true;
      } catch (error) {
        errors[key] = error instanceof Error ? error.message : String(error);
        return false;
      }
    },
    setProject: async () => true,
    busy: () => false,
    error: (key) => errors[key] ?? "",
  };
}

/** The open level goal of the fixture, with what a test changes. */
function goal(over: Partial<FolioGoal> = {}): FolioGoal {
  return { ...page.goals.find((known) => known.id === "g-level")!, ...over };
}

/** A goal that ended: its window full, judged a day ago. */
function ended(state: FolioGoal["state"], over: Partial<FolioGoal> = {}): FolioGoal {
  const open = goal();
  const window = [
    ...open.window,
    { id: "r-older-6", kind: "run" as const, title: "Trim spaces from tag names", outcome: "clean", run: "r-older-6", at_ms: NOW - 2 * DAY },
    { id: "r-older-4", kind: "run" as const, title: "Remove the unused export helper", outcome: "declined", run: "r-older-4", at_ms: NOW - 1.5 * DAY },
    { id: "r-cache", kind: "run" as const, title: "Cache the rendered preview", outcome: "failed", run: "r-cache", at_ms: NOW - DAY },
  ];
  return goal({ state, window, progress: { counted: 5, value: 2 }, settled_ms: NOW - DAY, ...over });
}

function show(shown: FolioGoal, goals: FolioGoal[] = page.goals): HTMLElement {
  render(
    <GoalDetail
      goal={shown}
      page={{ ...page, goals }}
      locale="en"
      actions={actions()}
      openable={(key) => ["past:run:r-older-7", "past:run:r-dates", "past:run:r-older-5", "lesson:l-1", "goal:g-next", "proposal:p-mic"].includes(key)}
      onOpen={(key) => opened.push(key)}
    />,
  );
  const detail = screen.getByTestId("folio-goal");
  // Every number a count: no percentage, and no hole where a value goes.
  expect(detail.textContent).not.toMatch(/[%％]/);
  expect(detail.textContent).not.toMatch(/\{\w+\}|folio\.goals\./);
  return detail;
}

const sections = (detail: HTMLElement) =>
  within(detail)
    .queryAllByTestId(/^folio-goal-section-/)
    .map((section) => section.dataset.testid!.replace("folio-goal-section-", ""));
const title = (detail: HTMLElement, testid: string) => within(detail).getByTestId(`${testid}-title`).textContent;
const meta = (detail: HTMLElement, testid: string) => within(detail).getByTestId(`${testid}-meta`).textContent;
/** The tone of a row's icon: the colour class on the first thing in it. */
const inkOf = (row: HTMLElement) => row.querySelector(".mt-1 > span")?.className.match(/text-(success|destructive|muted-foreground|warning|accent)/)?.[0];

beforeAll(async () => {
  setUiLanguage("en");
  await loadLocaleChunk("folio");
  useEventStore.setState({ assistantName: "Nova" });
});

beforeEach(() => {
  // Only the clock is fixed, so "1 day ago" reads the same on every run; timers stay real.
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  const data = workingOverview(NOW);
  page = projectPage(data, data.projects[0]);
  sent = [];
  opened = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      sent.push({ url: String(input), method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : undefined });
      if (String(input).endsWith("/give-up") && sent.at(-1)!.body && (sent.at(-1)!.body as { reason: string }).reason === "refuse") {
        return new Response(JSON.stringify({ detail: "Only the person at the app's window can do this." }), { status: 403 });
      }
      return new Response(JSON.stringify({ pinned: false, locked: false }), { status: 200 });
    }),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("an open goal", () => {
  it("says why it exists, what it expected, each place of its window and what counts toward it now", () => {
    const detail = show(goal());
    expect(sections(detail)).toEqual(["goal", "why", "bet", "evidence", "guardrails", "effect"]);
    expect(title(detail, "folio-goal-text")).toBe("At least 3 of the next 5 level-2 runs are merged unchanged.");
    expect(meta(detail, "folio-goal-text")).toBe("Set by Nova · set 3 days ago");
    expect(title(detail, "folio-goal-trigger")).toBe("The runs here were not yet good enough for the next level.");
    expect(title(detail, "folio-goal-baseline")).toBe("When it was set: 2 of the last 5 level-2 runs merged unchanged.");
    // The run behind its trigger opens from here.
    fireEvent.click(within(within(detail).getByTestId("folio-goal-behind")).getByRole("button"));
    expect(opened).toEqual(["past:run:r-older-5"]);
    expect(title(detail, "folio-goal-bet")).toBe("Expected: 2 of 5");
    expect(meta(detail, "folio-goal-bet")).toBe("So far here: 4 of 9");
    expect(title(detail, "folio-goal-progress")).toBe("2 of 5 runs so far, 1 of them merged unchanged.");
    // A filled place carries its outcome and opens its run; a place that waits opens nothing.
    const slots = within(detail).getAllByTestId("folio-goal-slot");
    expect(slots.map((slot) => [slot.dataset.place, slot.dataset.outcome ?? "", slot.querySelectorAll("button").length])).toEqual([
      ["2", "corrected", 1],
      ["1", "clean", 1],
      ["3", "", 0],
      ["4", "", 0],
      ["5", "", 0],
    ]);
    expect(within(slots[1]).getByTestId("folio-goal-slot-meta").textContent).toMatch(/^Merged unchanged · /);
    fireEvent.click(within(slots[1]).getByRole("button"));
    expect(opened.at(-1)).toBe("past:run:r-older-7");
    expect(title(detail, "folio-goal-guardrail")).toBe("Follow-up orders per run: judged at the end");
    expect(meta(detail, "folio-goal-guardrail")).toBe("before: a median of 1 over 5 \u00b7 now: a median of 1 over 2");
    // Not judged yet: the quiet shield, never the one that says it held.
    expect(within(detail).getByTestId("folio-goal-guardrail").dataset.judged).toBe("false");
    expect(inkOf(within(detail).getByTestId("folio-goal-guardrail"))).toBe("text-muted-foreground");
    expect(title(detail, "folio-goal-effect")).toBe("Counts toward it: every level-2 run");
    expect(meta(detail, "folio-goal-effect")).toBe("1 of 3 waiting proposals count toward it");
    // The count says it; the waiting proposals stand in "Needs you", not a second time here.
    expect(within(within(detail).getByTestId("folio-goal-section-effect")).getAllByRole("listitem")).toHaveLength(1);
    expect(within(detail).queryByTestId("folio-goal-next")).toBeNull();
    // Nothing of an end yet.
    expect(within(detail).queryByTestId("folio-goal-cause")).toBeNull();
    expect(within(detail).queryByTestId("folio-goal-lesson")).toBeNull();
  });

  it("shows six places of a long window, and the rest on request", () => {
    const detail = show(goal({ span: 8 }));
    const evidence = within(detail).getByTestId("folio-goal-section-evidence");
    expect(within(evidence).getAllByRole("listitem")).toHaveLength(6);
    fireEvent.click(within(evidence).getByTestId("folio-goal-view-all"));
    expect(within(evidence).getAllByTestId("folio-goal-slot")).toHaveLength(8);
  });

  it("frames one cell: the one its newest run lies in, of the work it counts; a goal for follow-up orders frames none", () => {
    const cells = page.record!.cells;
    const [fix, prototype] = cells;
    // A second kind of work at level 1, whose last run is newer than any of the goal's.
    const feature = { ...fix, kind: "feature" as const, last: [{ id: "r-feature", outcome: "clean" as const, at_ms: NOW - DAY }] };
    const all = [fix, prototype, feature];
    const level = goal({ subject: "1" });
    // Its newest counted run (r-dates) lies in "fix": that cell is framed, "feature" is not.
    expect(framedCell(level, all)).toBe(fix);
    expect(framingGoal([level], fix, all)).toBe(level);
    expect(framingGoal([level], feature, all)).toBeUndefined();
    expect(framingGoal([level], prototype, all)).toBeUndefined();
    // Its newest run in "feature": that one instead.
    const moved = goal({ subject: "1", window: [...goal().window, { ...goal().window[0], id: "r-feature", run: "r-feature" }] });
    expect(framedCell(moved, all)).toBe(feature);
    // None of its runs in a cell it counts: the only such cell, else none.
    const unseen = goal({ subject: "1", window: [], behind: [] });
    expect(framedCell(unseen, [fix, prototype])).toBe(fix);
    expect(framedCell(unseen, all)).toBeUndefined();
    expect(framedCell(goal({ state: "met", subject: "1" }), all)).toBeUndefined();
    const source = goal({ kind: "source", subject: "scout", window: [], behind: [] });
    expect(framedCell(source, [prototype])).toBe(prototype);
    expect(framedCell(source, all)).toBeUndefined();
    expect(framedCell(goal({ kind: "nudges", subject: "" }), all)).toBeUndefined();
    expect(countsToward(goal({ kind: "nudges", subject: "" }), { level: 4, source: "idea" })).toBe(true);
  });
});

describe("a goal that ended", () => {
  it("met: the result beside what it expected, and no controls but the pin", () => {
    const detail = show(ended("met", { progress: { counted: 5, value: 4 } }));
    expect(sections(detail)).toEqual(["goal", "why", "bet", "evidence", "guardrails", "result"]);
    expect(within(detail).getByTestId("folio-goal-state").textContent).toBe("Met");
    expect(title(detail, "folio-goal-progress")).toBe("4 of 5 runs were merged unchanged.");
    expect(meta(detail, "folio-goal-progress")).toBe("Expected: 2 of 5 · Met · judged yesterday");
    // Its five places, the newest first, none waiting.
    expect(within(detail).getAllByTestId("folio-goal-slot").map((slot) => slot.dataset.place)).toEqual(["5", "4", "3", "2", "1"]);
    expect(within(detail).getByTestId("folio-goal-pin")).toBeTruthy();
    expect(within(detail).queryByTestId("folio-goal-lock")).toBeNull();
    expect(within(detail).queryByTestId("folio-goal-not-this-one")).toBeNull();
    expect(within(detail).queryByTestId("folio-goal-effect")).toBeNull();
  });

  it("met at a cost: names the guardrail that got worse", () => {
    const rail = { metric: "median_nudges", baseline: { counted: 5, value: 1 }, reading: { counted: 5, value: 3 }, fell: true, too_few: false };
    const detail = show(
      ended("met_at_a_cost", { guardrails: [rail], reason: { ...goal().reason, code: "guardrail_fell", guardrails: ["median_nudges"] } }),
    );
    expect(within(detail).getByTestId("folio-goal-state").textContent).toBe("Met at a cost");
    expect(title(detail, "folio-goal-reason")).toBe("Met, but a guardrail got worse");
    expect(meta(detail, "folio-goal-reason")).toBe("Follow-up orders per run");
    expect(within(detail).getByTestId("folio-goal-guardrail").dataset.fell).toBe("true");
    expect(title(detail, "folio-goal-guardrail")).toBe("Follow-up orders per run: got worse");
    expect(meta(detail, "folio-goal-guardrail")).toBe("before: a median of 1 over 5 \u00b7 now: a median of 3 over 5");
  });

  it("missed: the cause when the backend examined one, with its quotes, and the lesson it left", () => {
    const cause = { code: "execution", evidence: [{ run: "r-dates", quote: "the tests were never run" }], until_ms: 0 };
    const lesson = { id: "l-1", text: "A speed claim needs the number before and after.", ts_ms: NOW - DAY };
    const detail = show(ended("missed", { cause, lesson }));
    expect(sections(detail)).toEqual(["goal", "why", "bet", "evidence", "guardrails", "result", "followed"]);
    expect(within(detail).getByTestId("folio-goal-state").textContent).toBe("Missed");
    expect(title(detail, "folio-goal-progress")).toBe("2 of 5 runs were merged unchanged.");
    expect(title(detail, "folio-goal-cause")).toBe("Cause: the coding agent failed sound work");
    expect(meta(detail, "folio-goal-cause")).toBe("quotes: 1");
    const quote = within(detail).getByTestId("folio-goal-cause-quote");
    expect(within(quote).getByTestId("folio-goal-cause-quote-title").textContent).toBe("the tests were never run");
    fireEvent.click(within(quote).getByRole("button"));
    expect(opened).toEqual(["past:run:r-dates"]);
    expect(title(detail, "folio-goal-lesson")).toBe("A speed claim needs the number before and after.");
    fireEvent.click(within(within(detail).getByTestId("folio-goal-lesson")).getByRole("button"));
    expect(opened.at(-1)).toBe("lesson:l-1");
  });

  it("missed, not examined: says so, also when the backend sends no cause at all", () => {
    const examined = show(ended("missed", { cause: { code: "not_examined", evidence: [], until_ms: 0 } }));
    expect(title(examined, "folio-goal-cause")).toBe("Cause: not examined");
    cleanup();
    const silent = show(ended("missed"));
    expect(title(silent, "folio-goal-cause")).toBe("Cause: not examined");
    expect(within(silent).getByTestId("folio-goal-cause").dataset.cause).toBe("not_examined");
    expect(within(silent).queryByTestId("folio-goal-cause-quote")).toBeNull();
    expect(within(silent).queryByTestId("folio-goal-section-followed")).toBeNull();
    cleanup();
    // Only a miss has a cause: a goal met or given up says nothing of one.
    for (const state of ["met", "given_up", "superseded"] as const) {
      expect(within(show(ended(state))).queryByTestId("folio-goal-cause")).toBeNull();
      cleanup();
    }
  });

  it("missed: the goal that followed it in the same pass, which names it as its parent", () => {
    const missed = ended("missed");
    const next = { ...goal(), id: "g-next", parents: [{ kind: "goal" as const, id: "g-level" }], opened_ms: NOW - DAY };
    const detail = show(missed, [missed, next]);
    const followup = within(detail).getByTestId("folio-goal-followup");
    expect(within(followup).getByTestId("folio-goal-followup-meta").textContent).toBe("the goal after it \u00b7 Open \u00b7 yesterday");
    fireEvent.click(within(followup).getByRole("button"));
    expect(opened).toEqual(["goal:g-next"]);
  });

  it("a guardrail is judged only over a full window: held then, never judged when the goal ended first", () => {
    const held = show(ended("met", { progress: { counted: 5, value: 4 }, guardrails: [{ ...goal().guardrails[0], reading: { counted: 5, value: 1 } }] }));
    expect(title(held, "folio-goal-guardrail")).toBe("Follow-up orders per run: held");
    expect(within(held).getByTestId("folio-goal-guardrail").dataset.judged).toBe("true");
    expect(inkOf(within(held).getByTestId("folio-goal-guardrail"))).toBe("text-success");
    cleanup();
    // Given up at 2 of 5: the backend never judged its guardrail.
    const reason = { ...goal().reason, code: "not_this_one", text: "Not now" };
    const early = show(ended("given_up", { reason, progress: { counted: 2, value: 1 }, window: goal().window }));
    expect(title(early, "folio-goal-guardrail")).toBe("Follow-up orders per run: not judged, its window did not fill");
    expect(within(early).getByTestId("folio-goal-guardrail").dataset.judged).toBe("false");
    expect(inkOf(within(early).getByTestId("folio-goal-guardrail"))).toBe("text-muted-foreground");
    cleanup();
    const replaced = show(ended("superseded", { reason: { ...reason, code: "level_fell", by: "" }, progress: { counted: 1, value: 0 } }));
    expect(title(replaced, "folio-goal-guardrail")).toBe("Follow-up orders per run: not judged, its window did not fill");
  });

  it("missed on the wrong goal: this kind of goal rests, until the day the backend says", () => {
    const detail = show(ended("missed", { cause: { code: "wrong_goal", evidence: [], until_ms: Date.UTC(2026, 11, 20, 12) } }));
    expect(title(detail, "folio-goal-cause")).toBe("Cause: the goal was not worth it or not reachable");
    expect(title(detail, "folio-goal-rests")).toBe("Goals of this kind rest here until Dec 20, 2026");
  });

  it("given up by the person: their reason, the rest it starts, and no lesson", () => {
    const reason = { ...goal().reason, code: "not_this_one", text: "Level 2 is not what matters now", until_ms: Date.UTC(2026, 11, 22, 12) };
    const detail = show(ended("given_up", { reason, progress: { counted: 2, value: 1 }, window: goal().window }));
    expect(within(detail).getByTestId("folio-goal-state").textContent).toBe("Given up");
    expect(title(detail, "folio-goal-reason")).toBe("Not this one, you said: Level 2 is not what matters now");
    expect(title(detail, "folio-goal-rests")).toBe("Goals of this kind rest here until Dec 22, 2026");
    cleanup();
    // Once the rest is over, it is not said any more.
    const over = show(ended("given_up", { reason: { ...reason, until_ms: NOW - DAY } }));
    expect(within(over).queryByTestId("folio-goal-rests")).toBeNull();
    expect(within(detail).queryByTestId("folio-goal-lesson")).toBeNull();
    // It ended with two of five places filled: only those stand.
    expect(within(detail).getAllByTestId("folio-goal-slot").map((slot) => slot.dataset.place)).toEqual(["2", "1"]);
  });

  it("given up by Folio when the project fell below its level and no goal could take its place", () => {
    const fell = ended("given_up", { reason: { ...goal().reason, code: "level_fell" }, progress: { counted: 1, value: 1 } });
    const detail = show(fell);
    expect(title(detail, "folio-goal-reason")).toBe("Given up: the project fell below level 2");
    expect(within(detail).queryByTestId("folio-goal-followup")).toBeNull();
  });

  it("given up by Folio: the source it no longer proposes from", () => {
    const source = goal({ kind: "source", subject: "idea", unit: "proposals", window: [], prediction: null, guardrails: [] });
    const detail = show({ ...source, state: "given_up", settled_ms: NOW - DAY, reason: { ...source.reason, code: "source_off" } });
    expect(title(detail, "folio-goal-reason")).toBe("Given up: Nova no longer proposes from this source");
  });

  it("replaced: why, and the goal that took its place, which opens", () => {
    const next = { ...goal(), id: "g-next", subject: "1", parents: [{ kind: "goal" as const, id: "g-level" }], opened_ms: NOW - DAY };
    const replaced = ended("superseded", { reason: { ...goal().reason, code: "level_fell", by: "g-next" }, progress: { counted: 1, value: 0 } });
    const detail = show(replaced, [replaced, next]);
    expect(within(detail).getByTestId("folio-goal-state").textContent).toBe("Replaced");
    expect(title(detail, "folio-goal-reason")).toBe("Replaced: the project fell below level 2");
    const followup = within(detail).getByTestId("folio-goal-followup");
    expect(within(followup).getByTestId("folio-goal-followup-title").textContent).toBe("Reach level 2");
    expect(within(followup).getByTestId("folio-goal-followup-meta").textContent).toBe("took its place \u00b7 Open \u00b7 yesterday");
    fireEvent.click(within(followup).getByRole("button"));
    expect(opened).toEqual(["goal:g-next"]);
    cleanup();
    // And the goal after it names the one before it.
    const after = show(next, [replaced, next]);
    expect(within(within(after).getByTestId("folio-goal-parent")).getByTestId("folio-goal-parent-meta").textContent).toMatch(
      /^the goal before it · Replaced · /,
    );
  });

  it("has an icon of its own for each end, in the tone of what it says", () => {
    const tones = (["open", "met", "met_at_a_cost", "missed", "given_up", "superseded"] as const).map((state) => {
      const { container } = render(<>{goalIcon({ state })}</>);
      const ink = container.firstElementChild!.className.match(/text-[a-z-]+/)?.[0];
      cleanup();
      return ink;
    });
    expect(tones).toEqual(["text-accent", "text-success", "text-warning", "text-destructive", "text-muted-foreground", "text-muted-foreground"]);
  });
});

describe("a goal from before the bet", () => {
  it("shows what it has: its sentence, its baseline and the places it counted, without a bet or guardrails", () => {
    const old = goal({
      trigger: { kind: "", runs: [], proposals: [] },
      prediction: null,
      guardrails: [],
      window: [],
      behind: [],
    });
    const detail = show(old);
    expect(sections(detail)).toEqual(["goal", "why", "evidence", "effect"]);
    expect(within(detail).queryByTestId("folio-goal-trigger")).toBeNull();
    expect(title(detail, "folio-goal-baseline")).toBe("When it was set: 2 of the last 5 level-2 runs merged unchanged.");
    // Two places counted, without their names; three wait.
    const slots = within(detail).getAllByTestId("folio-goal-slot");
    expect(slots.map((slot) => within(slot).getByTestId("folio-goal-slot-title").textContent)).toEqual([
      "Run 2 of 5",
      "Run 1 of 5",
      "Waits for run 3 of 5",
      "Waits for run 4 of 5",
      "Waits for run 5 of 5",
    ]);
  });

  it("one that ended before the bet says its result and nothing it does not know", () => {
    const old = goal({ state: "missed", settled_ms: NOW - DAY, progress: { counted: 5, value: 2 }, trigger: { kind: "", runs: [], proposals: [] } });
    const detail = show({ ...old, prediction: null, guardrails: [], window: [], behind: [] });
    expect(sections(detail)).toEqual(["goal", "why", "evidence", "result"]);
    expect(meta(detail, "folio-goal-progress")).toBe("Missed · judged yesterday");
    expect(within(detail).getAllByTestId("folio-goal-slot")).toHaveLength(5);
  });
});

describe("a goal with no baseline", () => {
  it("says no such run had finished when it was set, and too few to expect anything", () => {
    const fresh = goal({
      baseline: { counted: 0, value: 0 },
      prediction: { value: null, span: 5, so_far: { counted: 1, value: 0 }, too_few: true, needed: 5 },
    });
    const detail = show(fresh);
    expect(title(detail, "folio-goal-baseline")).toBe("When it was set, no such run had finished here.");
    expect(title(detail, "folio-goal-bet")).toBe("Too few here yet to expect anything");
    expect(meta(detail, "folio-goal-bet")).toBe("1 of the 5 needed to say");
  });
});

describe("the person's controls", () => {
  it("pin and lock an open goal through the goal's own route", async () => {
    const detail = show(goal());
    fireEvent.click(within(detail).getByTestId("folio-goal-pin"));
    await waitFor(() => expect(sent).toHaveLength(1));
    fireEvent.click(within(detail).getByTestId("folio-goal-lock"));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent.map((call) => [call.method, call.url, call.body])).toEqual([
      ["PUT", "/api/folio/goals/g-level", { pinned: true }],
      ["PUT", "/api/folio/goals/g-level", { locked: true }],
    ]);
    cleanup();
    // A pinned, locked goal offers to undo both.
    const marked = show(goal({ pinned: true, locked: true }));
    expect(within(marked).getByTestId("folio-goal-pin").textContent).toBe("Unpin");
    expect(within(marked).getByTestId("folio-goal-pin").getAttribute("aria-pressed")).toBe("true");
    expect(within(marked).getByTestId("folio-goal-lock").textContent).toBe("Unlock");
    fireEvent.click(within(marked).getByTestId("folio-goal-pin"));
    await waitFor(() => expect(sent).toHaveLength(3));
    fireEvent.click(within(marked).getByTestId("folio-goal-lock"));
    await waitFor(() => expect(sent).toHaveLength(4));
    expect(sent.slice(2).map((call) => [call.method, call.url, call.body])).toEqual([
      ["PUT", "/api/folio/goals/g-level", { pinned: false }],
      ["PUT", "/api/folio/goals/g-level", { locked: false }],
    ]);
    cleanup();
    // A pinned goal that ended can still be unpinned, though no longer locked.
    const old = show(ended("met", { pinned: true }));
    expect(within(old).queryByTestId("folio-goal-lock")).toBeNull();
    fireEvent.click(within(old).getByTestId("folio-goal-pin"));
    await waitFor(() => expect(sent).toHaveLength(5));
    expect(sent[4].body).toEqual({ pinned: false });
  });

  it('"not this one" asks for the reason in place and gives the goal up with it', async () => {
    const detail = show(goal());
    fireEvent.click(within(detail).getByTestId("folio-goal-not-this-one"));
    expect(screen.queryByRole("dialog")).toBeNull();
    const reason = within(detail).getByTestId("folio-goal-reason") as HTMLInputElement;
    expect(reason.maxLength).toBe(300);
    // Spaces alone are no reason.
    fireEvent.change(reason, { target: { value: "   " } });
    expect((within(detail).getByTestId("folio-goal-give-up") as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(reason, { target: { value: " Level 2 is not\twhat  matters " } });
    fireEvent.click(within(detail).getByTestId("folio-goal-give-up"));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toEqual({ url: "/api/folio/goals/g-level/give-up", method: "POST", body: { reason: "Level 2 is not what matters" } });
    // Sent: the form gives way to the controls again.
    await waitFor(() => expect(within(detail).queryByTestId("folio-goal-not-this-one-form")).toBeNull());
  });

  it("a refusal stays beside the control, with the reason kept", async () => {
    const detail = show(goal());
    fireEvent.click(within(detail).getByTestId("folio-goal-not-this-one"));
    fireEvent.change(within(detail).getByTestId("folio-goal-reason"), { target: { value: "refuse" } });
    fireEvent.click(within(detail).getByTestId("folio-goal-give-up"));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect((within(detail).getByTestId("folio-goal-reason") as HTMLInputElement).value).toBe("refuse");
  });

  it("cancel closes the form without sending anything", () => {
    const detail = show(goal());
    fireEvent.click(within(detail).getByTestId("folio-goal-not-this-one"));
    fireEvent.click(within(detail).getByRole("button", { name: "Cancel" }));
    expect(within(detail).queryByTestId("folio-goal-not-this-one-form")).toBeNull();
    expect(sent).toEqual([]);
  });
});
