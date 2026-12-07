/**
 * The competence map: a grid of kinds of work by level. Every one of the six
 * states is drawn with its own shape and word, a square's last five runs are
 * marks that open their run, the selected square says its counts in sentences,
 * the arrow keys move through the grid, an empty project still shows the map,
 * and in a narrow pane the map scrolls inside its own frame. No percentage
 * appears anywhere.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import type { CellOutcome, FolioCell } from "@/lib/folioApi";
import { useEventStore } from "@/store/events";
import { CompetenceMap, cellState, mapRows } from "./CompetenceMap";

const BASE: FolioCell = {
  source: "scout",
  kind: "fix",
  level: 1,
  settled: 0,
  clean: 0,
  corrected: 0,
  closed: 0,
  failed: 0,
  declined: 0,
  nudges: 0,
  mastered: false,
  progress: { verdict: "too_few", settled: 0, needed: 8, recent: null, before: null },
  last: [],
  standing: "",
};

/** A cell whose runs ended as `ends` says, the newest first (c clean, x corrected, r closed, f failed, d declined). */
function cell(over: Partial<FolioCell>, ends = ""): FolioCell {
  const names: Record<string, CellOutcome> = { c: "clean", x: "corrected", r: "closed", f: "failed", d: "declined" };
  const outcomes = [...ends].map((mark) => names[mark]);
  const made = { ...BASE, ...over };
  const counts = Object.fromEntries(Object.values(names).map((name) => [name, outcomes.filter((o) => o === name).length]));
  const enough = outcomes.length >= 8;
  return {
    ...made,
    ...counts,
    settled: outcomes.length,
    progress: over.progress ?? {
      verdict: enough ? "better" : "too_few",
      settled: outcomes.length,
      needed: 8,
      recent: enough ? { clean: outcomes.slice(0, 4).filter((o) => o === "clean").length, of: 4 } : null,
      before: enough ? { clean: outcomes.slice(4, 8).filter((o) => o === "clean").length, of: 4 } : null,
    },
    last: outcomes.slice(0, 5).map((outcome, index) => ({ id: `${made.kind}-${made.level}-${made.source}-${index + 1}`, outcome })),
  };
}

/** One project with every state on the map: five filled squares, the rest unknown. */
function everyState(): FolioCell[] {
  return [
    cell({ kind: "fix", level: 1, mastered: true }, "ccccxccc"),
    cell({ kind: "fix", level: 2 }, "cxcfcxrd"),
    cell({ kind: "test", level: 1 }, "cf"),
    cell({ kind: "feature", level: 2, standing: "losing" }, "ffxfcccc"),
    cell({ kind: "prototype", level: 3, standing: "resting" }, "fffdf"),
  ];
}

const square = (kind: string, level: number) =>
  screen.getAllByTestId("folio-map-cell").find((el) => el.dataset.kind === kind && el.dataset.level === String(level))!;

beforeAll(async () => {
  setUiLanguage("en");
  await loadLocaleChunk("folio");
});

beforeEach(() => {
  useEventStore.setState({ assistantName: "Nova" });
});

afterEach(cleanup);

describe("a cell's state", () => {
  it("is what the backend reports, then mastered, then whether there are runs enough for a verdict", () => {
    expect(cellState(undefined)).toBe("unknown");
    expect(cellState(cell({}))).toBe("unknown");
    expect(cellState(cell({}, "cf"))).toBe("too_few");
    expect(cellState(cell({}, "cxcfcxrd"))).toBe("learning");
    // Mastered needs five runs, a verdict eight: a mastered cell is not "too few".
    expect(cellState(cell({ mastered: true }, "ccccc"))).toBe("mastered");
    expect(cellState(cell({ mastered: true, standing: "losing" }, "ffxfcccc"))).toBe("losing");
    expect(cellState(cell({ standing: "resting" }, "fffdf"))).toBe("resting");
  });

  it("lays the cells out as six kinds of work by four levels, and keeps a kind it has no word for", () => {
    const rows = mapRows([...everyState(), cell({ kind: "survey" as FolioCell["kind"], level: 4 }, "c")]);
    expect(rows.map((row) => row.kind)).toEqual(["fix", "test", "feature", "prototype", "exploration", "chore", "survey"]);
    for (const row of rows) expect(row.squares.map((s) => s.level)).toEqual([1, 2, 3, 4]);
    expect(rows[6].squares[3].cells).toHaveLength(1);
  });
});

describe("the competence map", () => {
  it("is a grid: a row per kind of work, a column per level, every square a cell of it", () => {
    render(<CompetenceMap cells={everyState()} locale="en" />);
    const grid = screen.getByRole("grid", { name: "The competence map: kinds of work by level" });
    expect(within(grid).getAllByRole("columnheader").map((head) => head.textContent)).toEqual([
      "Kind of work",
      "Level 1",
      "Level 2",
      "Level 3",
      "Level 4",
    ]);
    expect(within(grid).getAllByRole("rowheader").map((head) => head.textContent)).toEqual([
      "Fix",
      "Missing test",
      "Feature",
      "Prototype",
      "Exploration",
      "Upkeep",
    ]);
    expect(within(grid).getAllByRole("row")).toHaveLength(7);
    expect(within(grid).getAllByRole("gridcell")).toHaveLength(24);
  });

  it("draws all six states, each with its own shape and its word", () => {
    render(<CompetenceMap cells={everyState()} locale="en" />);
    const seen = (kind: string, level: number) => {
      const el = square(kind, level);
      return [el.dataset.state, el.querySelector("svg[data-glyph]")?.getAttribute("data-glyph"), within(el).queryByTestId("folio-map-state")?.textContent ?? ""];
    };
    expect(seen("fix", 1)).toEqual(["mastered", "mastered", "Mastered"]);
    expect(seen("fix", 2)).toEqual(["learning", "learning", "Learning"]);
    // Too few runs says how many of the needed are in, as a count.
    expect(seen("test", 1)).toEqual(["too_few", "too_few", "Too few: 2 of 8"]);
    expect(seen("feature", 2)).toEqual(["losing", "losing", "Losing ground"]);
    expect(seen("prototype", 3)).toEqual(["resting", "resting", "Resting"]);
    // A square without a run is a dashed ring; its word is in its name and in the legend.
    expect(seen("chore", 4)).toEqual(["unknown", "unknown", ""]);
    expect(square("chore", 4).getAttribute("aria-label")).toBe("Upkeep, level 4: No run yet");
    // Six states, six different shapes: none is told apart by colour alone.
    const shapes = screen.getAllByTestId("folio-map-legend-state").map((item) => item.querySelector("svg")!.innerHTML);
    expect(new Set(shapes).size).toBe(6);
    expect(screen.getAllByTestId("folio-map-legend-state").map((item) => item.textContent)).toEqual([
      "No run yet",
      "Too few runs",
      "Learning",
      "Mastered",
      "Losing ground",
      "Resting",
    ]);
  });

  it("never shows losing ground or resting until the backend reports them", () => {
    const cells = everyState().map((known) => ({ ...known, standing: "" as const }));
    render(<CompetenceMap cells={cells} locale="en" />);
    const states = screen.getAllByTestId("folio-map-cell").flatMap((el) => el.dataset.state!.split(" "));
    expect(new Set(states)).toEqual(new Set(["unknown", "too_few", "learning", "mastered"]));
    expect(screen.getAllByTestId("folio-map-legend-state").map((item) => item.dataset.state)).toEqual(["unknown", "too_few", "learning", "mastered"]);
    expect(screen.getByTestId("folio-map").textContent).not.toMatch(/Losing ground|Resting/);
  });

  it("shows a square's last five runs as marks, the oldest first, with a shape per outcome", () => {
    render(<CompetenceMap cells={everyState()} locale="en" />);
    const marks = within(square("fix", 2)).getAllByTestId("folio-map-mark");
    // The newest first in the record ("cxcfc..."), so the newest is the last mark.
    expect(marks.map((mark) => mark.dataset.outcome)).toEqual(["clean", "failed", "clean", "corrected", "clean"]);
    expect(marks.map((mark) => mark.dataset.run)).toEqual(["fix-2-scout-5", "fix-2-scout-4", "fix-2-scout-3", "fix-2-scout-2", "fix-2-scout-1"]);
    // Fewer than five runs: the places not filled yet are dots, so five places always.
    const few = square("test", 1);
    expect(within(few).getAllByTestId("folio-map-mark")).toHaveLength(2);
    expect(within(few).getAllByTestId("folio-map-slot")).toHaveLength(3);
    // Five outcomes, five different shapes, each with its word.
    const legend = screen.getAllByTestId("folio-map-legend-mark");
    expect(legend.map((item) => item.textContent)).toEqual([
      "Merged unchanged",
      "Merged after you changed it",
      "Closed or rejected",
      "Failed",
      "Declined by the agent",
    ]);
    expect(new Set(legend.map((item) => item.querySelector("svg")!.innerHTML)).size).toBe(5);
  });

  it("a mark opens its run when the page holds it, and is only drawn when it does not", () => {
    const onOpenRun = vi.fn();
    const runs = new Map([["fix-2-scout-1", "Sort notes by the day they were written"]]);
    render(<CompetenceMap cells={everyState()} locale="en" runs={runs} onOpenRun={onOpenRun} />);
    const marks = within(square("fix", 2)).getAllByTestId("folio-map-mark");
    const newest = marks[4];
    expect(newest.tagName).toBe("BUTTON");
    expect(newest.getAttribute("aria-label")).toBe("Run 5 of 5, Merged unchanged: open it");
    expect(newest.getAttribute("title")).toBe("Merged unchanged · Sort notes by the day they were written");
    fireEvent.click(newest);
    expect(onOpenRun).toHaveBeenCalledWith("fix-2-scout-1");
    // A run the page no longer holds is drawn and named, not linked.
    expect(marks[0].tagName).toBe("SPAN");
    expect(marks[0].textContent).toBe("Merged unchanged");
    // Below the map the selected square names its runs, the newest first, in the tab order.
    fireEvent.click(square("fix", 2));
    const lines = within(screen.getByTestId("folio-map-detail")).getAllByTestId("folio-cell-run");
    expect(lines.map((line) => line.dataset.outcome)).toEqual(["clean", "corrected", "clean", "failed", "clean"]);
    const link = within(lines[0]).getByRole("button");
    expect(link.textContent).toBe("Merged unchangedSort notes by the day they were written");
    expect(link.tabIndex).toBe(0);
    fireEvent.click(link);
    expect(onOpenRun).toHaveBeenCalledTimes(2);
    expect(within(lines[1]).queryByRole("button")).toBeNull();
  });

  it("says the selected square's counts in sentences, as the list did", () => {
    render(<CompetenceMap cells={everyState()} locale="en" />);
    // Before any choice the first square with a run is the selected one.
    expect(square("fix", 1).getAttribute("aria-selected")).toBe("true");
    const detail = () => screen.getByTestId("folio-map-detail");
    expect(within(detail()).getByTestId("folio-cell-counts").textContent).toBe("8 runs: 7 merged unchanged, 1 merged after you changed it");
    expect(within(detail()).getByTestId("folio-cell-state").textContent).toBe("Mastered");
    expect(within(detail()).getByTestId("folio-cell-state").getAttribute("title")).toContain("At least four of its last five runs were merged unchanged.");

    fireEvent.click(square("fix", 2));
    expect(square("fix", 2).getAttribute("aria-selected")).toBe("true");
    expect(square("fix", 1).getAttribute("aria-selected")).toBe("false");
    const entry = within(detail()).getByTestId("folio-cell");
    expect(entry.textContent).toContain("Fix · level 2 work · found while reading the code");
    expect(within(entry).getByTestId("folio-cell-counts").textContent).toBe(
      "8 runs: 3 merged unchanged, 2 merged after you changed it, 1 closed or rejected, 1 failed, 1 declined by the agent",
    );
    expect(within(entry).getByTestId("folio-cell-progress").textContent).toBe(
      "Getting better: 2 of the last 4 runs merged unchanged, 1 of the 4 before.",
    );
    expect(entry.textContent).toContain("follow-up orders per run, median: 0");

    fireEvent.click(square("test", 1));
    expect(within(detail()).getByTestId("folio-cell-progress").textContent).toBe(
      "Too few runs to say whether it is getting better: 2 of the 8 needed.",
    );
    fireEvent.click(square("feature", 2));
    expect(within(detail()).getByTestId("folio-cell-standing").textContent).toBe(
      "Losing ground: its recent runs went worse than the ones before.",
    );
    fireEvent.click(square("prototype", 3));
    expect(within(detail()).getByTestId("folio-cell-standing").textContent).toBe("Resting: Nova starts none of this work by itself for now.");
    fireEvent.click(square("chore", 4));
    expect(within(detail()).getByTestId("folio-map-unknown").textContent).toBe(
      "Upkeep · level 4 workNo run of this kind of work at this level has come to an end yet.",
    );
  });

  it("names every square with its state and its counts", () => {
    render(<CompetenceMap cells={everyState()} locale="en" />);
    expect(square("fix", 2).getAttribute("aria-label")).toBe(
      "Fix, level 2: Learning. 8 runs: 3 merged unchanged, 2 merged after you changed it, 1 closed or rejected, 1 failed, 1 declined by the agent. " +
        "Getting better: 2 of the last 4 runs merged unchanged, 1 of the 4 before.",
    );
    expect(square("test", 1).getAttribute("aria-label")).toBe(
      "Missing test, level 1: Too few: 2 of 8. 2 runs: 1 merged unchanged, 1 failed. Too few runs to say whether it is getting better: 2 of the 8 needed.",
    );
  });

  it("keeps the record's cells apart when two sources share a square", () => {
    const cells = [cell({ kind: "fix", level: 1, source: "scout", mastered: true }, "ccccc"), cell({ kind: "fix", level: 1, source: "issue" }, "f")];
    render(<CompetenceMap cells={cells} locale="en" />);
    const shared = square("fix", 1);
    const tracks = within(shared).getAllByTestId("folio-map-track");
    expect(tracks.map((track) => `${track.dataset.source}:${track.dataset.state}`)).toEqual(["issue:too_few", "scout:mastered"]);
    expect(tracks[0].textContent).toContain("from an open issue");
    expect(shared.getAttribute("aria-label")).toBe(
      "Fix, level 1: from an open issue: Too few: 1 of 8. 1 run: 1 failed. Too few runs to say whether it is getting better: 1 of the 8 needed. " +
        "found while reading the code: Mastered. 5 runs: 5 merged unchanged. Too few runs to say whether it is getting better: 5 of the 8 needed.",
    );
    // Nothing is added up: the sentences below are the record's two cells.
    expect(within(screen.getByTestId("folio-map-detail")).getAllByTestId("folio-cell")).toHaveLength(2);
  });

  it("moves through the grid with the arrow keys, one square in the tab order", () => {
    render(<CompetenceMap cells={everyState()} locale="en" />);
    const tabbable = () => screen.getAllByTestId("folio-map-cell").filter((el) => el.tabIndex === 0);
    expect(tabbable()).toEqual([square("fix", 1)]);
    square("fix", 1).focus();
    const press = (key: string, more: Partial<KeyboardEventInit> = {}) => fireEvent.keyDown(document.activeElement!, { key, ...more });

    press("ArrowRight");
    expect(document.activeElement).toBe(square("fix", 2));
    // The square in focus is the selected one, and the only one in the tab order.
    expect(square("fix", 2).getAttribute("aria-selected")).toBe("true");
    expect(tabbable()).toEqual([square("fix", 2)]);
    expect(within(screen.getByTestId("folio-map-detail")).getByTestId("folio-cell").dataset.level).toBe("2");
    press("ArrowDown");
    expect(document.activeElement).toBe(square("test", 2));
    press("ArrowLeft");
    press("ArrowLeft");
    expect(document.activeElement).toBe(square("test", 1));
    press("ArrowUp");
    press("ArrowUp");
    expect(document.activeElement).toBe(square("fix", 1));
    press("End");
    expect(document.activeElement).toBe(square("fix", 4));
    press("Home");
    expect(document.activeElement).toBe(square("fix", 1));
    press("End", { ctrlKey: true });
    expect(document.activeElement).toBe(square("chore", 4));
    press("ArrowDown");
    press("ArrowRight");
    expect(document.activeElement).toBe(square("chore", 4));
    press("PageUp");
    expect(document.activeElement).toBe(square("fix", 4));
    press("PageDown");
    expect(document.activeElement).toBe(square("chore", 4));
    press("Home", { ctrlKey: true });
    expect(document.activeElement).toBe(square("fix", 1));
    // The marks are reached below the map, not by tabbing through twenty-four squares' worth of them.
    for (const mark of screen.getAllByTestId("folio-map-mark")) expect(mark.tabIndex).toBe(-1);
  });

  it("shows the whole map for a project without a settled run, every square unknown", () => {
    render(<CompetenceMap cells={[]} locale="en" />);
    const cells = screen.getAllByTestId("folio-map-cell");
    expect(cells).toHaveLength(24);
    for (const el of cells) expect(el.dataset.state).toBe("unknown");
    expect(screen.queryByTestId("folio-map-mark")).toBeNull();
    // Nothing is selected, so nothing is said below; the first square takes the keyboard.
    expect(screen.queryByTestId("folio-map-detail")).toBeNull();
    expect(cells.filter((el) => el.tabIndex === 0)).toEqual([square("fix", 1)]);
    fireEvent.focus(square("feature", 3));
    expect(screen.getByTestId("folio-map-unknown").textContent).toContain("Feature · level 3 work");
  });

  it("scrolls inside its own frame in a narrow pane, the kinds of work staying in view", () => {
    render(
      <div style={{ width: 320 }}>
        <CompetenceMap cells={everyState()} locale="en" />
      </div>,
    );
    // The frame scrolls sideways; the grid inside never gets narrower than its columns need.
    const frame = screen.getByTestId("folio-map-frame");
    expect(frame.className).toContain("overflow-x-auto");
    // The frame holds its absolutely placed hidden labels too; without this they widened the whole page.
    expect(frame.className).toContain("relative");
    const grid = screen.getByTestId("folio-map-grid");
    expect(grid.parentElement).toBe(frame);
    expect(grid.className).toContain("min-w-[41.5rem]");
    // The legend and the sentences stay outside the frame, so they wrap instead of scrolling away.
    expect(frame.contains(screen.getByTestId("folio-map-legend"))).toBe(false);
    expect(frame.contains(screen.getByTestId("folio-map-detail"))).toBe(false);
    for (const head of screen.getAllByRole("rowheader")) expect(head.className).toContain("sticky left-0");
  });

  it("shows no percentage anywhere, in any state", () => {
    render(<CompetenceMap cells={everyState()} locale="en" />);
    const scan = () => {
      expect(document.body.textContent).not.toMatch(/[%％]/);
      for (const el of document.body.querySelectorAll("[title], [aria-label]")) {
        expect(`${el.getAttribute("title") ?? ""}${el.getAttribute("aria-label") ?? ""}`).not.toMatch(/[%％]/);
      }
    };
    for (const el of screen.getAllByTestId("folio-map-cell")) {
      fireEvent.click(el);
      scan();
    }
    // No key reaches the screen unresolved, and every placeholder was filled.
    expect(document.body.textContent).not.toMatch(/folio\.record|\{\w+\}/);
  });
});
