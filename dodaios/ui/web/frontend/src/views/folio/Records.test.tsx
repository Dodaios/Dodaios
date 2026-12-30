/**
 * An entry of the history says what the run was, from the facts the backend
 * keeps for a settled run (`ENTRY_FACTS` in `tests/unit/folio/test_folio_learning.py`):
 * when it ended, its work or else its branch, the agent that built it, its pull
 * request or branch with the link to it, its thread, and Folio's note or, for
 * a merge, what the merge changed. A proposal dropped before any run keeps its
 * own note.
 */
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, within } from "@testing-library/react";

import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import type { FolioRun, RunState } from "@/lib/folioApi";
import { useEventStore } from "@/store/events";
import { pullRequestOfUrl, usePullRequestPanelStore } from "@/store/idePullRequest";
import { PastDetail } from "./Records";
import { workingOverview } from "./testFixtures";
import { inkDay } from "./words";

const STARTED = Date.UTC(2026, 2, 1, 12);
const ENDED = Date.UTC(2026, 2, 4, 12);

/** A settled run of the fixtures, begun and ended on different days. */
function settled(id: string, over: Partial<FolioRun> = {}): FolioRun {
  const run = workingOverview().runs.find((known) => known.id === id)!;
  return { ...run, started_ms: STARTED, updated_ms: ENDED, ...over };
}

function entry(run: FolioRun, titles: ReadonlyMap<string, string> = new Map([[run.proposal, "Sort notes by the day they were written"]])) {
  const { getByTestId } = render(<PastDetail run={run} titles={titles} locale="en" />);
  return getByTestId("folio-chronicle-entry");
}

beforeAll(async () => {
  setUiLanguage("en");
  await loadLocaleChunk("folio");
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("an entry of the history", () => {
  it("is dated by when the run ended, not when it began", () => {
    const shown = entry(settled("r-dates"));
    expect(inkDay(ENDED, "en")).not.toBe(inkDay(STARTED, "en"));
    expect(within(shown).getByText(inkDay(ENDED, "en"))).toBeTruthy();
    expect(within(shown).queryByText(inkDay(STARTED, "en"))).toBeNull();
  });

  it("is titled by its work, and by its branch once its work has left the page", () => {
    const run = settled("r-dates");
    expect(within(entry(run)).getByRole("heading").textContent).toBe("Sort notes by the day they were written");
    cleanup();
    expect(within(entry(run, new Map())).getByRole("heading").textContent).toBe("folio/sort-by-day");
  });

  it("says how the run ended, a merge as the good end and a failure as the bad one", () => {
    const ink = (state: RunState, said: string) => {
      const outcome = within(entry(settled("r-dates", { state, pr: null }))).getByText(said, { selector: "p" });
      cleanup();
      return ["text-success", "text-destructive", "text-muted-foreground"].filter((tone) => outcome.classList.contains(tone));
    };
    expect(ink("merged", "merged")).toEqual(["text-success"]);
    expect(ink("failed", "failed")).toEqual(["text-destructive"]);
    expect(ink("closed", "rejected")).toEqual(["text-muted-foreground"]);
    expect(ink("declined", "declined by the agent")).toEqual(["text-muted-foreground"]);
  });

  it("strikes through the title of work that ended without a merge, unless the agent declined it", () => {
    const struck = (state: RunState) => {
      const heading = within(entry(settled("r-dates", { state }))).getByRole("heading");
      cleanup();
      return heading.querySelector("s")?.textContent ?? "";
    };
    expect(struck("merged")).toBe("");
    expect(struck("declined")).toBe("");
    for (const state of ["closed", "failed", "stopped"] as const) {
      expect(struck(state)).toBe("Sort notes by the day they were written");
    }
  });

  it("says what a merge changed when Folio wrote no note", () => {
    const run = settled("r-dates");
    expect(run.note).toBe("");
    expect(within(entry(run)).getByTestId("folio-chronicle-note").textContent).toBe("The list sorts by the date written in the note.");
    cleanup();
    // A note of Folio's comes first.
    expect(within(entry({ ...run, note: "Merged after the person changed it." })).getByTestId("folio-chronicle-note").textContent).toBe(
      "Merged after the person changed it.",
    );
  });

  it("says no summary of a change that never landed", () => {
    const summary = "The list sorts by the date written in the note.";
    for (const state of ["closed", "failed", "stopped", "declined"] as const) {
      const run = settled("r-dates", { state, note: "" });
      expect(run.summary).toBe(summary);
      const shown = entry(run);
      expect(within(shown).queryByTestId("folio-chronicle-note")).toBeNull();
      expect(shown.textContent).not.toContain(summary);
      cleanup();
    }
  });

  it("names the agent that built it and its pull request, and links to the pull request and the thread", () => {
    const run = settled("r-dates");
    const shown = entry(run);
    const who = within(shown).getByTestId("folio-run-who");
    expect(within(who).getByTestId("folio-agent").textContent).toBe("pilot");
    const badge = within(who).getByTestId("folio-pr-badge");
    expect(badge.dataset.state).toBe("merged");
    expect(badge.textContent).toContain("226");
    const link = within(shown).getByTestId("folio-open-pr");
    expect(link.getAttribute("href")).toBe(run.pr!.url);
    expect(within(shown).getByTestId("folio-open-thread")).toBeTruthy();
    usePullRequestPanelStore.setState({ current: null });
    try {
      // In a browser the link is the browser's own: it opens GitHub in a new tab.
      expect(fireEvent.click(link)).toBe(true);
      expect(usePullRequestPanelStore.getState().current).toBeNull();
      // In the desktop app the link opens the pull request in the IDE's Pull request tab,
      // and only there: the browser does not follow it to a second window.
      vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
      expect(fireEvent.click(link)).toBe(false);
      expect(usePullRequestPanelStore.getState().current).toEqual(pullRequestOfUrl(run.pr!.url));
    } finally {
      usePullRequestPanelStore.setState({ current: null });
      useEventStore.setState({ activeSection: "folio" });
    }
  });

  it("links to a pull request only on the web", () => {
    const run = settled("r-dates");
    const shown = entry({ ...run, pr: { ...run.pr!, url: "javascript:alert(1)" } });
    expect(within(shown).queryByTestId("folio-open-pr")).toBeNull();
    expect([...shown.querySelectorAll("a")].map((a) => a.getAttribute("href"))).toEqual([]);
    expect(within(shown).getByTestId("folio-open-thread")).toBeTruthy();
    cleanup();
    const plain = "http://git.example.com/harbor-notes/pull/226";
    expect(within(entry({ ...run, pr: { ...run.pr!, url: plain } })).getByTestId("folio-open-pr").getAttribute("href")).toBe(plain);
  });

  it("names the branch of a run that stayed local, without a link to a pull request", () => {
    const shown = entry(settled("r-older-4"));
    const who = within(shown).getByTestId("folio-run-who");
    expect(within(who).getByTestId("folio-agent").textContent).toBe("pilot");
    expect(within(who).getByTestId("folio-branch").textContent).toBe("folio/r-older-4");
    expect(within(shown).queryByTestId("folio-open-pr")).toBeNull();
    expect(within(shown).getByTestId("folio-chronicle-note").textContent).toBe("The helper is used by the print view, so nothing was removed.");
  });
});

describe("an entry of a proposal dropped before any run", () => {
  it("keeps the note it was dropped with, struck through", () => {
    const dropped = workingOverview().proposals.find((known) => known.id === "p-theme")!;
    expect(dropped.state).toBe("discarded");
    const { getByTestId } = render(<PastDetail proposal={dropped} titles={new Map()} locale="en" />);
    const shown = getByTestId("folio-chronicle-entry");
    expect(within(shown).getByRole("heading").querySelector("s")?.textContent).toBe("A sepia reading theme");
    expect(within(shown).getByTestId("folio-chronicle-note").textContent).toBe("You discarded this.");
  });
});
