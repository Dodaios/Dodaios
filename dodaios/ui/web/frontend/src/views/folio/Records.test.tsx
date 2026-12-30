/**
 * An entry of the history says what the run was, from the facts the backend
 * keeps for a settled run (`ENTRY_FACTS` in `tests/unit/folio/test_folio_learning.py`):
 * when it ended, its work or else its branch, the agent that built it, its pull
 * request or branch with the link to it, its thread, and Folio's note or, for
 * a merge, what the merge changed. A proposal dropped before any run keeps its
 * own note.
 */
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, within } from "@testing-library/react";

import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import type { FolioRun, RunState } from "@/lib/folioApi";
import { useIdeBrowserLinkStore } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { useEventStore } from "@/store/events";
import { pullRequestOfUrl, usePullRequestPanelStore } from "@/store/idePullRequest";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { PastDetail } from "./Records";
import { workingOverview } from "./testFixtures";

const STARTED = Date.UTC(2026, 2, 1, 12);
const ENDED = Date.UTC(2026, 2, 4, 12);

/** A settled run of the fixtures, begun and ended on different days. */
function settled(id: string, over: Partial<FolioRun> = {}): FolioRun {
  const run = workingOverview().runs.find((known) => known.id === id)!;
  return { ...run, started_ms: STARTED, updated_ms: ENDED, ...over };
}

function entry(
  run: FolioRun,
  titles: ReadonlyMap<string, string> = new Map([[run.proposal, "Sort notes by the day they were written"]]),
  locale = "en",
) {
  const { getByTestId } = render(<PastDetail run={run} titles={titles} locale={locale} />);
  return getByTestId("folio-chronicle-entry");
}

// The days below are read in one time zone, wherever the tests run.
const zone = process.env.TZ;

beforeAll(async () => {
  process.env.TZ = "UTC";
  setUiLanguage("en");
  await loadLocaleChunk("folio");
});

afterAll(() => {
  if (zone === undefined) delete process.env.TZ;
  else process.env.TZ = zone;
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("an entry of the history", () => {
  it("is dated by when the run ended, not when it began", () => {
    const shown = entry(settled("r-dates"));
    expect(within(shown).getByText("Mar 4, 2026")).toBeTruthy();
    expect(within(shown).queryByText("Mar 1, 2026")).toBeNull();
  });

  it("writes its day the way the person's language does", () => {
    const shown = entry(settled("r-dates"), undefined, "de");
    expect(within(shown).getByText("4. März 2026")).toBeTruthy(); // i18n-allow: German date fixture.
    expect(shown.textContent).not.toContain("Mar 4, 2026");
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
    const agent = within(who).getByTestId("folio-agent");
    expect([agent.textContent, agent.getAttribute("title")]).toEqual(["pilot", "The coding agent that built it"]);
    const badge = within(who).getByTestId("folio-pr-badge");
    expect(badge.dataset.state).toBe("merged");
    expect(badge.textContent).toBe("Pull request #226merged");
    const number = within(badge).getByRole("link", { name: "Pull request #226" });
    expect([number.getAttribute("href"), number.getAttribute("target")]).toEqual([run.pr!.url, "_blank"]);
    const said = within(badge).getByTestId("folio-pr-draft");
    expect([said.textContent, said.className.includes("text-[hsl(var(--gh-merged))]")]).toEqual(["merged", true]);
    expect(within(who).getByTestId("folio-pr-checks").textContent).toBe("Checks: passed");
    const link = within(shown).getByRole("link", { name: "Open on GitHub" });
    expect(link.dataset.testid).toBe("folio-open-pr");
    expect([link.getAttribute("href"), link.getAttribute("target"), link.getAttribute("rel")]).toEqual([run.pr!.url, "_blank", "noreferrer"]);
    const thread = within(shown).getByRole("button", { name: "Open the agent's thread" });
    expect([thread.dataset.testid, thread.getAttribute("title")]).toEqual(["folio-open-thread", "Every step the coding agent took, in the Agentic IDE"]);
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

  it("opens the agent's thread, and the pull request beside it only in the desktop app", () => {
    const run = settled("r-dates");
    const reset = () => {
      useEventStore.setState({ activeSection: "folio" });
      useIdeThreadsStore.setState({ selection: { projectId: "", sessionId: null } });
      useIdeBrowserLinkStore.setState({ pending: null });
    };
    reset();
    // The coding view reports itself to the backend; nothing answers here.
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}")));
    try {
      fireEvent.click(within(entry(run)).getByTestId("folio-open-thread"));
      expect([useEventStore.getState().activeSection, useIdeThreadsStore.getState().selection?.sessionId]).toEqual(["agentic-ide", "thread-dates"]);
      // In a browser there is no side browser: only the thread opens.
      expect(useIdeBrowserLinkStore.getState().pending).toBeNull();
      cleanup();
      reset();
      vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
      fireEvent.click(within(entry(run)).getByTestId("folio-open-thread"));
      expect(useIdeThreadsStore.getState().selection?.sessionId).toBe("thread-dates");
      expect(useIdeBrowserLinkStore.getState().pending?.url).toBe(run.pr!.url);
    } finally {
      reset();
    }
  });

  it("names no agent when the run names none", () => {
    const who = within(entry(settled("r-dates", { provider: "", agent_id: "" }))).getByTestId("folio-run-who");
    expect(within(who).queryByTestId("folio-agent")).toBeNull();
    expect(within(who).getByTestId("folio-pr-badge")).toBeTruthy();
  });

  it("shows the pull request of work that ended without a merge as closed, the way GitHub does", () => {
    for (const state of ["closed", "failed", "stopped"] as const) {
      const badge = within(entry(settled("r-dates", { state }))).getByTestId("folio-pr-badge");
      expect(badge.dataset.state).toBe("closed");
      expect(badge.textContent).toBe("Pull request #226closed");
      expect(within(badge).getByTestId("folio-pr-draft").classList.contains("text-destructive")).toBe(true);
      expect(badge.querySelector("svg")?.classList.contains("lucide-git-pull-request-closed")).toBe(true);
      cleanup();
    }
    const merged = within(entry(settled("r-dates"))).getByTestId("folio-pr-badge");
    expect(merged.querySelector("svg")?.classList.contains("lucide-git-merge")).toBe(true);
    expect(within(merged).getByTestId("folio-pr-draft").classList.contains("text-destructive")).toBe(false);
  });

  it("links the checks to the check run GitHub named, and only on the web", () => {
    const run = settled("r-dates");
    const actions = "https://github.com/example/harbor-notes/actions/runs/9002";
    const checks = within(entry({ ...run, pr: { ...run.pr!, checks: "failing", checks_url: actions } })).getByRole("link", {
      name: "Checks: failed",
    });
    expect(checks.dataset.testid).toBe("folio-pr-checks");
    expect([checks.getAttribute("href"), checks.getAttribute("target")]).toEqual([actions, "_blank"]);
    cleanup();
    const shown = entry({ ...run, pr: { ...run.pr!, checks_url: "javascript:alert(1)" } });
    expect(within(shown).getByTestId("folio-pr-checks").textContent).toBe("Checks: passed");
    expect(within(shown).queryByRole("link", { name: "Checks: passed" })).toBeNull();
    cleanup();
    // GitHub reported no checks: the line says nothing of them.
    expect(within(entry({ ...run, pr: { ...run.pr!, checks: "" } })).queryByTestId("folio-pr-checks")).toBeNull();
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
    const known = workingOverview().proposals.find((proposal) => proposal.id === "p-theme")!;
    expect(known.state).toBe("discarded");
    // Dated by when it was dropped, not when it was proposed.
    const dropped = { ...known, created_ms: STARTED, updated_ms: ENDED };
    const { getByTestId } = render(<PastDetail proposal={dropped} titles={new Map()} locale="en" />);
    const shown = getByTestId("folio-chronicle-entry");
    expect(within(shown).getByText("Mar 4, 2026")).toBeTruthy();
    expect(within(shown).queryByText("Mar 1, 2026")).toBeNull();
    expect(within(shown).getByRole("heading").querySelector("s")?.textContent).toBe("A sepia reading theme");
    expect(within(shown).getByTestId("folio-chronicle-note").textContent).toBe("You discarded this.");
  });

  it("says how it ended, a failure in the bad tone", () => {
    const known = workingOverview().proposals.find((proposal) => proposal.id === "p-theme")!;
    const said = (state: typeof known.state, word: string) => {
      const { getByTestId } = render(<PastDetail proposal={{ ...known, state }} titles={new Map()} locale="en" />);
      const outcome = within(getByTestId("folio-chronicle-entry")).getByText(word, { selector: "p" });
      cleanup();
      return ["text-destructive", "text-muted-foreground"].filter((tone) => outcome.classList.contains(tone));
    };
    expect(said("discarded", "discarded")).toEqual(["text-muted-foreground"]);
    expect(said("failed", "failed")).toEqual(["text-destructive"]);
  });
});
