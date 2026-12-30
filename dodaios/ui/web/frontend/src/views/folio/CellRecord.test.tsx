/**
 * What Folio knows about one kind of work: each of the six states has its own
 * shape and word, the detail says the counts in sentences and names the last
 * runs, with no legend and no paragraph that explains, and no percentage
 * appears anywhere.
 */
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

import { loadLocaleChunk, setUiLanguage, translate as t } from "@/i18n";
import type { CellOutcome, FolioCell } from "@/lib/folioApi";
import { useEventStore } from "@/store/events";
import { CellDetail, StateGlyph, cellMeta, cellState, cellTitle, stateLabel, type CellState } from "./CellRecord";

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
  const counts = Object.fromEntries(Object.values(names).map((name) => [name, outcomes.filter((o) => o === name).length]));
  const enough = outcomes.length >= 8;
  return {
    ...BASE,
    ...counts,
    settled: outcomes.length,
    progress: {
      verdict: enough ? "better" : "too_few",
      settled: outcomes.length,
      needed: 8,
      recent: enough ? { clean: outcomes.slice(0, 4).filter((o) => o === "clean").length, of: 4 } : null,
      before: enough ? { clean: outcomes.slice(4, 8).filter((o) => o === "clean").length, of: 4 } : null,
    },
    last: outcomes.slice(0, 5).map((outcome, index) => ({ id: `run-${index + 1}`, outcome, at_ms: 1000 - index })),
    ...over,
  };
}

beforeAll(async () => {
  setUiLanguage("en");
  await loadLocaleChunk("folio");
  useEventStore.setState({ assistantName: "Nova" });
});

afterEach(cleanup);

describe("the state of a kind of work", () => {
  it("is one of six, and the backend's standing wins over the counts", () => {
    expect(cellState(undefined)).toBe("unknown");
    expect(cellState(cell({}))).toBe("unknown");
    expect(cellState(cell({}, "cf"))).toBe("too_few");
    expect(cellState(cell({}, "cxcfcxrd"))).toBe("learning");
    expect(cellState(cell({ mastered: true }, "ccccxccc"))).toBe("mastered");
    expect(cellState(cell({ mastered: true, standing: "losing" }, "ccccxccc"))).toBe("losing");
    expect(cellState(cell({ standing: "resting" }, "cf"))).toBe("resting");
  });

  it("has a shape of its own for each, so it reads without colour", () => {
    const states: CellState[] = ["unknown", "too_few", "learning", "mastered", "losing", "resting"];
    const drawn = states.map((state) => {
      const { container } = render(<StateGlyph state={state} />);
      const svg = container.querySelector("svg")!;
      expect(svg.getAttribute("data-glyph")).toBe(state);
      expect(svg.getAttribute("aria-hidden")).toBe("true");
      const shape = svg.innerHTML;
      cleanup();
      return shape;
    });
    expect(new Set(drawn).size).toBe(states.length);
  });

  it("is said in words, with counts and never a percentage", () => {
    expect(stateLabel(t, cell({}, "cf"))).toBe("Too few runs: 2 of 8");
    expect(stateLabel(t, cell({}, "cxcfcxrd"))).toBe("Learning");
    expect(cellTitle(t, cell({ level: 2 }, "c"), false)).toBe("Fix · level 2 work");
    expect(cellTitle(t, cell({ level: 2, source: "issue" }, "c"), true)).toBe("Fix · level 2 work · from an open issue");
    expect(cellMeta(t, cell({ mastered: true }, "ccccxccc"))).toBe("Mastered · 8 runs");
    expect(cellMeta(t, cell({}, "cccc" + "c"))).toBe("Too few runs: 5 of 8");
    expect(cellMeta(t, cell({ standing: "resting" }, "f"))).toBe("Resting · 1 run");
  });
});

describe("the detail of a kind of work", () => {
  it("says the state, the counts and the progress in sentences, and names the runs it can open", () => {
    const onOpenRun = vi.fn();
    const runs = new Map([["run-2", "Dates ignore the time zone"]]);
    render(<CellDetail cell={cell({ nudges: 1.5 }, "cxcfcxrd")} shared={false} locale="en" runs={runs} onOpenRun={onOpenRun} />);
    const detail = screen.getByTestId("folio-cell");
    expect(detail.dataset.state).toBe("learning");
    expect(within(detail).getByRole("heading", { name: "Fix · level 1 work" })).toBeTruthy();
    expect(within(detail).getByTestId("folio-cell-state").textContent).toBe("Learning");
    expect(within(detail).getByTestId("folio-cell-counts").textContent).toBe(
      "8 runs: 3 merged unchanged, 2 merged after you changed it, 1 closed or rejected, 1 failed, 1 declined by the agent",
    );
    expect(within(detail).getByTestId("folio-cell-progress").textContent).toBe(
      "Getting better: 2 of the last 4 runs merged unchanged, 1 of the 4 before.",
    );
    expect(detail.textContent).toContain("follow-up orders per run, median: 1.5");
    // The runs by name, the newest first; only one the page holds is a link.
    const lines = within(detail).getAllByTestId("folio-cell-run");
    expect(lines.map((line) => line.dataset.outcome)).toEqual(["clean", "corrected", "clean", "failed", "clean"]);
    expect(lines.map((line) => line.querySelectorAll("button").length)).toEqual([0, 1, 0, 0, 0]);
    fireEvent.click(within(lines[1]).getByRole("button", { name: /Dates ignore the time zone/ }));
    expect(onOpenRun).toHaveBeenCalledWith("run-2");
    // No legend of the shapes and no paragraph about what they mean: every run says how it ended in words.
    expect(within(detail).queryByTestId("folio-cell-legend")).toBeNull();
    expect(lines.map((line) => line.textContent)).toEqual([
      "Merged unchanged",
      "Merged after you changed itDates ignore the time zone",
      "Merged unchanged",
      "Failed",
      "Merged unchanged",
    ]);
    expect(within(detail).getByTestId("folio-cell-state").getAttribute("title")).toBeNull();
    expect(detail.textContent).not.toContain("%");
    expect(detail.textContent).not.toMatch(/\{\w+\}|folio\./);
  });

  it("says what the backend reports about its standing as the state's tooltip, and nothing when it reports none", () => {
    const { rerender } = render(<CellDetail cell={cell({}, "cf")} shared={false} locale="en" runs={new Map()} onOpenRun={() => undefined} />);
    expect(screen.getByTestId("folio-cell-state").getAttribute("title")).toBeNull();
    expect(screen.getByTestId("folio-cell-progress").dataset.verdict).toBe("too_few");
    const meant = { losing: "Losing ground: it was mastered before one of its last five runs, and is not now.", resting: "Resting: Nova starts none of this work by itself for now." };
    for (const standing of ["losing", "resting"] as const) {
      rerender(<CellDetail cell={cell({ standing }, "cxcfcxrd")} shared locale="en" runs={new Map()} onOpenRun={() => undefined} />);
      const detail = screen.getByTestId("folio-cell");
      expect(detail.dataset.state).toBe(standing);
      const said = screen.getByTestId("folio-cell-state");
      expect(said.textContent).toBe(standing === "losing" ? "Losing ground" : "Resting");
      expect(said.getAttribute("title")).toBe(meant[standing]);
      // The state is said once, as the state line: no paragraph repeats it.
      expect(detail.textContent?.split(said.textContent!).length).toBe(2);
      expect(within(detail).queryByTestId("folio-cell-legend")).toBeNull();
      expect(detail.textContent).not.toMatch(/\{\w+\}|folio\./);
    }
  });
});
