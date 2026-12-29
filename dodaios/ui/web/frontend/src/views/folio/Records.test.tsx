/**
 * An entry of the history says what the run was, from the facts the backend
 * keeps for a settled run (`ENTRY_FACTS` in `tests/unit/folio/test_folio_learning.py`):
 * when it ended, its work or else its branch, the agent that built it, its pull
 * request or branch with the link to it, its thread, and Folio's note or, for
 * a merge, what the merge changed.
 */
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, within } from "@testing-library/react";

import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import type { FolioRun } from "@/lib/folioApi";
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

  it("says what a merge changed when Folio wrote no note", () => {
    const run = settled("r-dates");
    expect(run.note).toBe("");
    expect(within(entry(run)).getByTestId("folio-chronicle-note").textContent).toBe("The list sorts by the date written in the note.");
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
    // In the desktop app the link opens the pull request in the IDE's Pull request tab.
    vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
    usePullRequestPanelStore.setState({ current: null });
    try {
      fireEvent.click(link);
      expect(usePullRequestPanelStore.getState().current).toEqual(pullRequestOfUrl(run.pr!.url));
    } finally {
      usePullRequestPanelStore.setState({ current: null });
      useEventStore.setState({ activeSection: "folio" });
    }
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
