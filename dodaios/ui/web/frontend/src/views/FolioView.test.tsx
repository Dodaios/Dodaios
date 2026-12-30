/**
 * Folio: the first visit asks which projects to look after and shows why the
 * assistant chose the ones it did; after that a project's page is one column:
 * a field for an idea, the kinds of work as a filter, and sections of rows
 * (what needs the person, the pull requests in work, the ideas, the history,
 * what it learned). Every row opens its own detail over the list, with a way
 * back, its action and, for a run, the link to its coding thread; no row
 * leaves the page by itself.
 * Every action reaches its route, and a failure is said beside the control,
 * never in a toast.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { FolioView } from "@/views/FolioView";
import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import type { FolioGoal, FolioOverview } from "@/lib/folioApi";
import { useEventStore } from "@/store/events";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useLinkChoiceStore } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { pullRequestOfUrl, usePullRequestPanelStore } from "@/store/idePullRequest";
import { folioKeys } from "@/hooks/useFolio";
import { firstVisitOverview, localDiff, readingOverview, workingOverview } from "@/views/folio/testFixtures";

type Call = { url: string; method: string; body: unknown };

let state: FolioOverview;
let calls: Call[];
/** Routes that answer with a failure: path suffix → [status, sentence]. */
let failing: Record<string, [number, string]>;

/** A small stand-in for the backend: it answers the contract and moves the state as the real one would. */
function backend() {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const body = typeof init?.body === "string" ? (JSON.parse(init.body) as Record<string, unknown>) : undefined;
    calls.push({ url, method, body });
    const json = (payload: unknown, status = 200) => new Response(JSON.stringify(payload), { status });
    for (const [suffix, [status, detail]] of Object.entries(failing)) {
      if (url.endsWith(suffix)) return json({ detail }, status);
    }
    if (url === "/api/folio") return json(state);
    const project = /^\/api\/folio\/projects\/([^/]+)$/.exec(url);
    if (project && method === "PUT") {
      const found = state.projects.find((p) => p.key === decodeURIComponent(project[1]))!;
      if (body?.choice) {
        found.choice = body.choice as typeof found.choice;
        found.enabled = found.choice === "auto" ? found.active : found.choice === "on";
      }
      if (body?.mode) found.mode = body.mode as typeof found.mode;
      return json(found);
    }
    if (url === "/api/folio/confirm") {
      state.first_visit = false;
      return json({ ok: true });
    }
    if (url === "/api/folio/pause") {
      state.paused = Boolean(body?.paused);
      return json({ ok: true });
    }
    const proposal = /^\/api\/folio\/proposals\/([^/]+)\/(seal|discard)$/.exec(url);
    if (proposal) {
      const found = state.proposals.find((p) => p.id === proposal[1])!;
      found.state = proposal[2] === "seal" ? "queued" : "discarded";
      found.needs_seal = false;
      return json({ ok: true });
    }
    if (url === "/api/folio/proposals") {
      state.proposals.unshift({
        id: "p-own", project: String(body?.project), source: "person", kind: "feature", title: String(body?.title), why: "",
        prompt: String(body?.prompt), hypothesis: "", measure: "", objection: "", size: "small", level: 1, evidence: [],
        state: "proposed", needs_seal: true, rested: false, note: "", run: "", created_ms: Date.now(), updated_ms: Date.now(),
      });
      return json(state.proposals[0]);
    }
    if (/\/runs\/[^/]+\/diff$/.test(url)) return json(localDiff());
    const run = /^\/api\/folio\/runs\/([^/]+)\/(approve|changes|reject|stop)$/.exec(url);
    if (run) {
      const found = state.runs.find((r) => r.id === run[1])!;
      if (run[2] === "approve") found.state = "merged";
      if (run[2] === "reject") found.state = "closed";
      if (run[2] === "stop") found.state = "stopped";
      return json({ ok: true });
    }
    if (url === "/api/folio/scout") return json({ ok: true });
    const goal = /^\/api\/folio\/goals\/([^/]+)(\/give-up)?$/.exec(url);
    if (goal) {
      const found = state.goals.find((g) => g.id === goal[1])!;
      if (goal[2]) {
        // "Not this one": given up with the person's reason, and no lesson.
        Object.assign(found, {
          state: "given_up",
          settled_ms: Date.now(),
          reason: { ...found.reason, code: "not_this_one", text: String(body?.reason), until_ms: Date.now() + 14 * 86_400_000 },
        });
        return json({ ok: true });
      }
      if (typeof body?.pinned === "boolean") found.pinned = body.pinned;
      if (typeof body?.locked === "boolean") found.locked = body.locked;
      return json({ pinned: found.pinned, locked: found.locked });
    }
    return json({ detail: "Not found" }, 404);
  });
}

/** The page's query client, so a test can stand in for the `FolioChanged` event. */
let client: QueryClient;

function renderView() {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <FolioView />
    </QueryClientProvider>,
  );
}

/** The calls that changed something, as `METHOD path`. */
const writes = () => calls.filter((c) => c.method !== "GET").map((c) => `${c.method} ${c.url}`);

beforeAll(async () => {
  setUiLanguage("en");
  await loadLocaleChunk("folio");
});

beforeEach(() => {
  state = workingOverview();
  calls = [];
  failing = {};
  useEventStore.setState({ activeSection: "folio", toasts: [], assistantName: "Nova" });
  // The person chose to open links in the app; the choice itself is tested with its dialog.
  useLinkChoiceStore.setState({ preference: "app", asking: null });
  vi.stubGlobal("fetch", backend());
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** Back on the list, with every section shown whole. */
function wholeList(): void {
  const back = screen.queryByTestId("folio-back");
  if (back) fireEvent.click(back);
  for (const more of screen.queryAllByTestId("folio-view-all")) {
    if (more.getAttribute("aria-expanded") !== "true") fireEvent.click(more);
  }
}

/** The keys of the rows of the whole list, in list order. */
const rowKeys = () => {
  wholeList();
  return screen.queryAllByTestId("folio-row").map((row) => row.dataset.key);
};

/** The keys of the rows of one section as it stands. */
const groupKeys = (id: string) => within(screen.getByTestId(`folio-group-${id}`)).getAllByTestId("folio-row").map((row) => row.dataset.key);

/** A row of the list by its key, from wherever the page stands. */
function rowOf(key: string): HTMLElement {
  wholeList();
  const row = screen.getAllByTestId("folio-row").find((r) => r.dataset.key === key);
  if (!row) throw new Error(`no row ${key}; rows: ${rowKeys().join(", ")}`);
  return row;
}

/** Opens a row of the list and returns its detail, which stands over the list. */
function openRow(key: string): HTMLElement {
  fireEvent.click(rowOf(key));
  return screen.getByTestId("folio-pane");
}

/** The coding thread the Agentic IDE shows. */
const threadOpen = () => useIdeThreadsStore.getState().selection?.sessionId;

/** The mode that is on in a mode switch (`folio-modes`), as its number. */
const modeOn = (switcher: HTMLElement) =>
  within(switcher)
    .getAllByRole("radio")
    .find((radio) => radio.getAttribute("aria-checked") === "true")
    ?.dataset.testid?.replace("folio-mode-", "");

describe("the first visit", () => {
  beforeEach(() => {
    state = firstVisitOverview();
  });

  it("lists every project, with the active one switched on and the numbers it was chosen by", async () => {
    renderView();
    const sheet = await screen.findByTestId("folio-first-visit");
    expect(within(sheet).getByRole("heading", { name: "Which projects shall I look after?" })).toBeTruthy();
    const rows = within(sheet).getAllByTestId("folio-choice-row");
    expect(rows).toHaveLength(6);
    // The project in use stands first, switched on, and says who chose it and why.
    expect(rows[0].dataset.project).toBe("harbor-notes");
    expect(within(rows[0]).getByTestId("folio-choice-switch").getAttribute("aria-checked")).toBe("true");
    const reason = within(rows[0]).getByTestId("folio-choice-reason");
    expect(reason.textContent).toContain("Chosen by Nova: active");
    expect(reason.textContent).toContain("Last 14 days: commits 23, agent threads 6");
    // The others are off and say so.
    for (const row of rows.slice(1)) {
      expect(within(row).getByTestId("folio-choice-switch").getAttribute("aria-checked")).toBe("false");
      expect(within(row).getByTestId("folio-choice-reason").textContent).toContain("Left off by Nova: quiet");
      // A mode is only picked for a project that is switched on.
      expect(within(row).queryByTestId("folio-modes")).toBeNull();
    }
    expect(modeOn(within(rows[0]).getByTestId("folio-modes"))).toBe("1");
    expect(screen.getByTestId("folio-choice-count").textContent).toBe("Switched on: 1 of 6");
    // Nothing of the working page shows before the choice is confirmed.
    expect(screen.queryByTestId("folio-project")).toBeNull();
    expect(screen.queryByTestId("folio-pause")).toBeNull();
  });

  it("switches a project on, sets its mode, and hands the choice back", async () => {
    renderView();
    await screen.findByTestId("folio-first-visit");
    const row = () => screen.getAllByTestId("folio-choice-row").find((r) => r.dataset.project === "tide-table")!;
    fireEvent.click(within(row()).getByTestId("folio-choice-switch"));
    await waitFor(() => expect(within(row()).getByTestId("folio-choice-switch").getAttribute("aria-checked")).toBe("true"));
    expect(calls).toContainEqual({ url: "/api/folio/projects/tide-table", method: "PUT", body: { choice: "on" } });
    expect(within(row()).getByTestId("folio-choice-reason").textContent).toContain("Switched on by you");

    fireEvent.click(within(row()).getByTestId("folio-mode-2"));
    await waitFor(() => expect(modeOn(within(row()).getByTestId("folio-modes"))).toBe("2"));
    expect(calls).toContainEqual({ url: "/api/folio/projects/tide-table", method: "PUT", body: { mode: 2 } });

    fireEvent.click(within(row()).getByTestId("folio-choice-auto"));
    await waitFor(() => expect(within(row()).getByTestId("folio-choice-switch").getAttribute("aria-checked")).toBe("false"));
    expect(calls).toContainEqual({ url: "/api/folio/projects/tide-table", method: "PUT", body: { choice: "auto" } });
  });

  it("confirms once and then shows the page", async () => {
    renderView();
    fireEvent.click(await screen.findByTestId("folio-confirm"));
    await screen.findByTestId("folio-project");
    expect(writes()).toEqual(["POST /api/folio/confirm"]);
    expect(screen.queryByTestId("folio-first-visit")).toBeNull();
    // A project with nothing in it yet says what happens next.
    expect(screen.getByTestId("folio-proposals-empty").textContent).toBe(
      "Nova reads this project and writes its first proposals within the hour.",
    );
  });

  it("says a failed confirmation beside the button, not in a toast", async () => {
    failing = { "/confirm": [500, "The choice could not be saved."] };
    renderView();
    fireEvent.click(await screen.findByTestId("folio-confirm"));
    expect((await screen.findByRole("alert")).textContent).toBe("The choice could not be saved.");
    expect(screen.getByTestId("folio-first-visit")).toBeTruthy();
    expect(useEventStore.getState().toasts).toEqual([]);
  });
});

describe("while the project library is still being read", () => {
  it("shows a calm line instead of an empty list, and the list by itself once it has arrived", async () => {
    state = readingOverview();
    renderView();
    const reading = await screen.findByTestId("folio-reading");
    expect(reading.getAttribute("role")).toBe("status");
    expect(reading.textContent).toContain("Nova is reading your projects.");
    // Still the first-visit page, with its question; no list, no error, nothing to confirm yet.
    expect(screen.getByRole("heading", { name: "Which projects shall I look after?" })).toBeTruthy();
    expect(screen.queryAllByTestId("folio-choice-row")).toEqual([]);
    expect(screen.queryByTestId("folio-choice-empty")).toBeNull();
    expect(screen.queryByTestId("folio-error")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByTestId("folio-confirm")).toBeNull();

    // The backend has read the library and says so (`FolioChanged` invalidates this key).
    state = firstVisitOverview();
    await client.invalidateQueries({ queryKey: folioKeys.all });
    await waitFor(() => expect(screen.getAllByTestId("folio-choice-row")).toHaveLength(6));
    expect(screen.queryByTestId("folio-reading")).toBeNull();
    expect(screen.queryByTestId("folio-refreshing")).toBeNull();
    expect(screen.getByTestId("folio-confirm")).toBeTruthy();
  });

  it("shows the projects it already has, with a small note that the list is being refreshed", async () => {
    state = { ...firstVisitOverview(), syncing: true };
    renderView();
    await waitFor(() => expect(screen.getAllByTestId("folio-choice-row")).toHaveLength(6));
    expect(screen.queryByTestId("folio-reading")).toBeNull();
    expect(screen.getByTestId("folio-refreshing").textContent).toBe("The list is being refreshed.");
    expect(screen.getByTestId("folio-confirm")).toBeTruthy();
  });

  it("says the same on a later visit, instead of claiming that no project is switched on", async () => {
    state = { ...readingOverview(), first_visit: false };
    renderView();
    expect((await screen.findByTestId("folio-reading")).textContent).toContain("is reading your projects");
    expect(screen.queryByTestId("folio-none")).toBeNull();
  });

  it("really finds no project: then it says how one gets here", async () => {
    state = { ...readingOverview(), syncing: false };
    renderView();
    expect((await screen.findByTestId("folio-choice-empty")).textContent).toContain("No coding project was found");
    expect(screen.queryByTestId("folio-reading")).toBeNull();
  });
});

describe("a project's page", () => {
  it("opens on the project where the most waits, with its mode and its level in counts", async () => {
    renderView();
    const page = await screen.findByTestId("folio-project");
    expect(page.dataset.project).toBe("harbor-notes");
    const tabs = screen.getAllByTestId("folio-tab");
    // Only projects that are switched on get a tab.
    expect(tabs.map((tab) => tab.dataset.project)).toEqual(["harbor-notes", "tide-table"]);
    // Two proposals to approve and one review; the queued proposal waits for nobody.
    expect(within(tabs[0]).getByTestId("folio-tab-waiting").textContent).toBe("3");
    expect(modeOn(screen.getByTestId("folio-modes"))).toBe("1");
    const level = screen.getByTestId("folio-level");
    expect(level.textContent).toContain("Level 2 of 4");
    expect(within(level).getByTestId("folio-level-numbers").textContent).toBe("7 of 9 merged, 5 unchanged");
    expect(level.textContent).not.toContain("%");
    expect(screen.getByTestId("folio-status").textContent).toContain("In work now: Search finds notes with accents.");
  });

  it("is one column of sections, each a list of rows, and opens nothing by itself", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    // The idea field stands first, then the kinds, then the sections.
    const page = screen.getByTestId("folio-project");
    const order = ["folio-idea-form", "folio-kinds", "folio-inbox"].map((id) => within(page).getByTestId(id));
    expect(order[0].compareDocumentPosition(order[1]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(order[1].compareDocumentPosition(order[2]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByTestId("folio-pane")).toBeNull();
    expect(within(screen.getByTestId("folio-inbox")).getAllByRole("heading").map((h) => h.textContent)).toEqual([
      "Needs you",
      "Pull requests",
      "Ideas",
      "History",
      "Learned",
    ]);
    expect(groupKeys("needs")).toEqual(["review:r-paste", "proposal:p-mic", "proposal:p-sync"]);
    expect(groupKeys("work")).toEqual(["work:r-search"]);
    expect(groupKeys("ideas")).toEqual(["proposal:p-export"]);
    expect(groupKeys("past")).toEqual([
      "past:run:r-dates",
      "past:run:r-cache",
      "past:run:r-older-7",
      "past:proposal:p-theme",
      "past:run:r-older-6",
      "past:run:r-older-5",
    ]);
    // A section shows six rows; "View all" shows the rest and folds them away again.
    expect(groupKeys("learned")).toHaveLength(6);
    const more = within(screen.getByTestId("folio-group-learned")).getByTestId("folio-view-all");
    expect(more.textContent).toBe("View all");
    expect(more.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(more);
    // The newest first, whatever it is; the checks, which carry no time, stand last.
    expect(groupKeys("learned")).toEqual([
      "source:scout",
      "source:idea",
      "goal:g-source",
      "cell:scout:fix:1",
      "goal:g-level",
      "goal:g-nudges",
      "cell:scout:prototype:3",
      "lesson:l-1",
      "lesson:l-2",
      "goal:g-first",
      "check:c-tests",
      "check:c-lock",
    ]);
    fireEvent.click(within(screen.getByTestId("folio-group-learned")).getByTestId("folio-view-all"));
    expect(groupKeys("learned")).toHaveLength(6);
    // A section that fits has no such link.
    expect(within(screen.getByTestId("folio-group-needs")).queryByTestId("folio-view-all")).toBeNull();
  });

  it("a row is one button: an icon for its state, a title and a line of facts, nothing at its right", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    wholeList();
    for (const row of screen.getAllByTestId("folio-row")) {
      expect(row.tagName).toBe("BUTTON");
      expect(row.querySelectorAll("button, a")).toHaveLength(0);
      expect(within(row).getByTestId("folio-row-icon").querySelector("svg")).toBeTruthy();
      // The state icon is the one picture in a row: no marks, no badge, nothing at the right.
      expect(row.querySelectorAll("svg")).toHaveLength(1);
      expect([...row.children].map((part) => (part as HTMLElement).dataset.testid ?? "text")).toEqual(["folio-row-icon", "text"]);
      expect(within(row).getByTestId("folio-row-title").textContent).not.toBe("");
      expect(row.textContent).not.toContain("%");
    }
    const review = rowOf("review:r-paste");
    expect(within(review).getByTestId("folio-row-title").textContent).toBe("Open: Pasting a picture keeps its file name");
    const meta = within(review).getByTestId("folio-row-meta").textContent ?? "";
    // Three facts at most, and the last one is the time the section is sorted by.
    expect(meta.split(" \u00b7 ")).toEqual(["#231", "Fix", "updated 35 minutes ago"]);
    for (const row of screen.getAllByTestId("folio-row")) {
      const facts = (within(row).getByTestId("folio-row-meta").textContent ?? "").split(" \u00b7 ");
      expect(facts.length).toBeLessThanOrEqual(3);
      if (row.dataset.type !== "check") expect(facts[facts.length - 1]).toMatch(/^(created|updated) /);
    }
    // A run in work without a pull request says that it is a local branch.
    expect(within(rowOf("work:r-search")).getByTestId("folio-row-meta").textContent).toContain("Local branch");
    expect(within(rowOf("proposal:p-mic")).getByTestId("folio-row-meta").textContent).toBe("Fix \u00b7 created 50 minutes ago");
  });

  it("the kinds of work in the project filter every section, one at a time", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const pills = () => screen.getAllByTestId("folio-kind");
    expect(pills()[0].dataset.kind).toBe("all");
    expect(pills()[0].getAttribute("aria-pressed")).toBe("true");
    // Only kinds that occur here, and no count on any of them.
    const kinds = pills().slice(1).map((pill) => pill.dataset.kind!);
    expect(kinds).toContain("fix");
    expect(new Set(kinds).size).toBe(kinds.length);
    for (const pill of pills()) expect(pill.textContent).not.toMatch(/\d/);
    const everything = rowKeys();

    fireEvent.click(pills().find((pill) => pill.dataset.kind === "fix")!);
    expect(pills().filter((pill) => pill.getAttribute("aria-pressed") === "true").map((pill) => pill.dataset.kind)).toEqual(["fix"]);
    const fixes = rowKeys();
    expect(fixes).toContain("review:r-paste");
    expect(fixes).toContain("cell:scout:fix:1");
    expect(fixes).not.toContain("cell:scout:prototype:3");
    expect(fixes).not.toContain("proposal:p-sync");
    // A settled run keeps the kind of its work: the history is cut down too, not emptied.
    expect(groupKeys("past")).toEqual(["past:run:r-dates", "past:run:r-older-7", "past:run:r-older-6", "past:run:r-older-5", "past:run:r-older-4"]);
    expect(fixes).not.toContain("past:run:r-cache");
    // What has no kind of work (a goal, a source, a check, a lesson) stands only under "All".
    expect(fixes.filter((key) => /^(goal|source|check|lesson):/.test(key ?? ""))).toEqual([]);
    expect(fixes.length).toBeLessThan(everything.length);
    for (const key of fixes) expect(everything).toContain(key);

    fireEvent.click(pills()[0]);
    expect(rowKeys()).toEqual(everything);
  });

  it("opens a detail over the list at every width, and comes back to the row it left", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const pane = openRow("proposal:p-sync");
    expect(within(pane).getByTestId("folio-proposal").dataset.proposal).toBe("p-sync");
    // The list gives way to the detail: nothing stands beside it.
    expect(screen.queryByTestId("folio-inbox")).toBeNull();
    expect(screen.queryByTestId("folio-idea-form")).toBeNull();
    fireEvent.click(within(pane).getByTestId("folio-back"));
    expect(screen.queryByTestId("folio-pane")).toBeNull();
    expect(document.activeElement).toBe(screen.getAllByTestId("folio-row").find((row) => row.dataset.key === "proposal:p-sync"));
  });

  it("comes back to a row that was folded away: its section stays unfolded and the row has the focus", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const learned = () => screen.getByTestId("folio-group-learned");
    const rowIn = (key: string) => within(learned()).queryAllByTestId("folio-row").find((row) => row.dataset.key === key);
    fireEvent.click(within(learned()).getByTestId("folio-view-all"));
    // A row beyond the six a section shows before "View all".
    const deep = groupKeys("learned")[8];
    fireEvent.click(rowIn(deep!)!);
    expect(screen.getByTestId("folio-pane")).toBeTruthy();
    fireEvent.click(screen.getByTestId("folio-back"));
    // The list is drawn anew, folded to six rows by itself; the row the person came from stands all the same.
    expect(rowIn(deep!)).toBeTruthy();
    expect(document.activeElement).toBe(rowIn(deep!));
    expect(within(learned()).getByTestId("folio-view-all").getAttribute("aria-expanded")).toBe("true");
    // A row of the first six needs nothing unfolded.
    const near = groupKeys("learned")[1];
    fireEvent.click(within(learned()).getByTestId("folio-view-all"));
    fireEvent.click(rowIn(near!)!);
    fireEvent.click(screen.getByTestId("folio-back"));
    expect(document.activeElement).toBe(rowIn(near!));
    expect(within(learned()).getByTestId("folio-view-all").getAttribute("aria-expanded")).toBe("false");
  });

  it("opens GitHub PR rows directly in the Pull request tab, while proposals and runs without a PR open their Folio detail", async () => {
    vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
    useIdeThreadsStore.setState({ selection: { projectId: "", sessionId: null } });
    usePullRequestPanelStore.setState({ current: null });
    try {
      renderView();
      await screen.findByTestId("folio-project");
      // In work, without a PR yet: its detail opens in Folio, with stop and the thread link one click further.
      const work = openRow("work:r-search");
      expect(useEventStore.getState().activeSection).toBe("folio");
      expect(threadOpen()).toBeNull();
      expect(within(work).getByTestId("folio-stop")).toBeTruthy();
      fireEvent.click(within(work).getByTestId("folio-open-thread"));
      expect(useEventStore.getState().activeSection).toBe("agentic-ide");
      expect(threadOpen()).toBe("thread-search");
      useEventStore.setState({ activeSection: "folio" });
      fireEvent.click(within(work).getByTestId("folio-back"));

      // A merged run with a GitHub PR: clicking the row opens the PR directly in the Pull request tab.
      useIdeThreadsStore.setState({ selection: { projectId: "", sessionId: null } });
      fireEvent.click(rowOf("past:run:r-dates"));
      expect(screen.queryByTestId("folio-pane")).toBeNull();
      expect(useEventStore.getState().activeSection).toBe("agentic-ide");
      expect(threadOpen()).toBe("thread-dates");
      expect(usePullRequestPanelStore.getState().current).toEqual(pullRequestOfUrl(state.runs.find((run) => run.id === "r-dates")!.pr!.url));
      expect(useIdeSidePanelStore.getState().tabs).toContain("pull-request");

      // A run waiting for review on GitHub: clicking the row opens its PR directly in the Pull request tab too.
      useEventStore.setState({ activeSection: "folio" });
      usePullRequestPanelStore.setState({ current: null });
      fireEvent.click(rowOf("review:r-paste"));
      expect(screen.queryByTestId("folio-pane")).toBeNull();
      expect(useEventStore.getState().activeSection).toBe("agentic-ide");
      expect(threadOpen()).toBe("thread-paste");
      expect(usePullRequestPanelStore.getState().current).toEqual(pullRequestOfUrl("https://github.com/example/harbor-notes/pull/231"));
    } finally {
      usePullRequestPanelStore.setState({ current: null });
      useEventStore.setState({ activeSection: "folio" });
    }
  });

  it("no row holds an action or a link: the stop, the decision and the thread link live in the detail", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    wholeList();
    for (const row of screen.getAllByTestId("folio-row")) {
      expect(row.querySelectorAll("button, a, [role='button'], [role='link']")).toHaveLength(0);
      for (const id of ["folio-stop", "folio-open-thread", "folio-approve"]) expect(within(row).queryByTestId(id)).toBeNull();
    }
  });

  it("in the desktop app a GitHub PR without a coding thread still switches to the IDE and opens the Pull request tab", async () => {
    vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
    state.runs.find((run) => run.id === "r-dates")!.thread = "";
    try {
      renderView();
      await screen.findByTestId("folio-project");
      fireEvent.click(rowOf("past:run:r-dates"));
      expect(useEventStore.getState().activeSection).toBe("agentic-ide");
      expect(usePullRequestPanelStore.getState().current).toEqual(pullRequestOfUrl(state.runs.find((run) => run.id === "r-dates")!.pr!.url));
      expect(useIdeSidePanelStore.getState().tabs).toContain("pull-request");
      // A run without a PR opens its Folio detail; its thread link opens its thread alone.
      usePullRequestPanelStore.setState({ current: null });
      useEventStore.setState({ activeSection: "folio" });
      fireEvent.click(within(openRow("work:r-search")).getByTestId("folio-open-thread"));
      expect(threadOpen()).toBe("thread-search");
      expect(usePullRequestPanelStore.getState().current).toBeNull();
    } finally {
      usePullRequestPanelStore.setState({ current: null });
      useEventStore.setState({ activeSection: "folio" });
    }
  });

  it("changes the mode in its switch, where every mode says what it means", async () => {
    renderView();
    const first = await screen.findByTestId("folio-mode-1");
    expect(first.getAttribute("title")).toContain("Nothing runs until you approve it.");
    expect(first.textContent).toContain("Proposals wait");
    fireEvent.click(screen.getByTestId("folio-mode-3"));
    await waitFor(() => expect(modeOn(screen.getByTestId("folio-modes"))).toBe("3"));
    expect(calls).toContainEqual({ url: "/api/folio/projects/harbor-notes", method: "PUT", body: { mode: 3 } });
  });

  it("says in a plain sentence why nothing can run", async () => {
    state.projects[0].blocked = "The folder has changes that are not committed.";
    renderView();
    expect((await screen.findByTestId("folio-blocked")).textContent).toContain("The folder has changes that are not committed.");
  });

  it("pauses and resumes everything", async () => {
    renderView();
    fireEvent.click(await screen.findByTestId("folio-pause"));
    await screen.findByTestId("folio-resume");
    expect(calls).toContainEqual({ url: "/api/folio/pause", method: "POST", body: { paused: true } });
    expect(screen.getByTestId("folio-status").textContent).toContain("Everything is paused.");
    fireEvent.click(screen.getByTestId("folio-resume"));
    await screen.findByTestId("folio-pause");
    expect(calls).toContainEqual({ url: "/api/folio/pause", method: "POST", body: { paused: false } });
  });

  it("keeps the project list one click away", async () => {
    renderView();
    fireEvent.click(await screen.findByTestId("folio-projects-open"));
    const sheet = screen.getByTestId("folio-projects");
    expect(within(sheet).getAllByTestId("folio-choice-row")).toHaveLength(3);
    const kiln = within(sheet).getAllByTestId("folio-choice-row").find((r) => r.dataset.project === "kiln")!;
    fireEvent.click(within(kiln).getByTestId("folio-choice-switch"));
    await waitFor(() => expect(calls).toContainEqual({ url: "/api/folio/projects/kiln", method: "PUT", body: { choice: "on" } }));
    fireEvent.click(screen.getByTestId("folio-projects-done"));
    await waitFor(() => expect(screen.getAllByTestId("folio-tab")).toHaveLength(3));
  });

  it("says what to do when no project is switched on", async () => {
    for (const project of state.projects) project.enabled = false;
    renderView();
    expect((await screen.findByTestId("folio-none")).textContent).toContain("No project is switched on");
  });
});

describe("proposals", () => {
  it("reads one in the pane: its facts, its hypothesis and measure, the critic's objection and the order", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const exploration = within(openRow("proposal:p-sync")).getByTestId("folio-proposal");
    expect(exploration.dataset.proposal).toBe("p-sync");
    expect(exploration.textContent).toContain("Exploration");
    expect(exploration.textContent).toContain("found while reading the code");
    expect(within(exploration).getByTestId("folio-hypothesis").textContent).toContain(
      "Most sync timeouts are a rejected token on the first attempt, not a slow server.",
    );
    expect(within(exploration).getByTestId("folio-hypothesis").textContent).toContain("Measured by");
    expect(within(exploration).getByTestId("folio-objection").textContent).toContain("Twenty runs on one machine say little");
    // Level 3 work in a level 2 project says so.
    expect(within(exploration).getByTestId("folio-above-level").textContent).toContain("above the project's level 2");
    // The order is folded away until it is asked for.
    expect(within(exploration).queryByTestId("folio-prompt")).toBeNull();
    fireEvent.click(within(exploration).getByTestId("folio-prompt-toggle"));
    expect(within(exploration).getByTestId("folio-prompt").textContent).toContain("Explore, do not fix yet.");

    // An idea taken from the team chat names where it came from, and waits for the approval.
    const mic = within(openRow("proposal:p-mic")).getByTestId("folio-proposal");
    expect(mic.textContent).toContain("from team talk");
    expect(within(mic).getByTestId("folio-seal").textContent).toBe("Build it");
    expect(within(mic).queryByTestId("folio-above-level")).toBeNull();
    expect(within(mic).queryByTestId("folio-objection")).toBeNull();

    // An approved proposal says so instead of showing the controls.
    const queued = within(openRow("proposal:p-export")).getByTestId("folio-proposal");
    expect(within(queued).getByTestId("folio-sealed").textContent).toContain("Approved.");
    expect(within(queued).queryByTestId("folio-seal")).toBeNull();
  });

  it("approves a proposal, which then waits for a coding agent", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    fireEvent.click(within(openRow("proposal:p-mic")).getByTestId("folio-seal"));
    await waitFor(() => expect(writes()).toEqual(["POST /api/folio/proposals/p-mic/seal"]));
    // It stays open, approved, and in the list it has moved from "Needs you" to the ideas.
    expect(await within(screen.getByTestId("folio-pane")).findByTestId("folio-sealed")).toBeTruthy();
    fireEvent.click(screen.getByTestId("folio-back"));
    expect(groupKeys("ideas")).toContain("proposal:p-mic");
    expect(groupKeys("needs")).not.toContain("proposal:p-mic");
  });

  it("says a failed approval beside the control, never in a toast", async () => {
    failing = { "/seal": [409, "No coding agent is signed in. Sign in, then approve again."] };
    renderView();
    await screen.findByTestId("folio-project");
    const pane = openRow("proposal:p-mic");
    fireEvent.click(within(pane).getByTestId("folio-seal"));
    expect((await within(pane).findByRole("alert")).textContent).toBe("No coding agent is signed in. Sign in, then approve again.");
    expect(useEventStore.getState().toasts).toEqual([]);
  });

  it("discards a proposal, which then stands struck through in the history", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    fireEvent.click(within(openRow("proposal:p-mic")).getByTestId("folio-discard"));
    await waitFor(() => expect(writes()).toEqual(["POST /api/folio/proposals/p-mic/discard"]));
    await waitFor(() => expect(rowKeys()).toContain("past:proposal:p-mic"));
    expect(rowKeys()).not.toContain("proposal:p-mic");
    const entry = within(openRow("past:proposal:p-mic")).getByTestId("folio-chronicle-entry");
    expect(entry.dataset.outcome).toBe("discarded");
    expect(entry.querySelector("s")?.textContent).toBe("Keep the chosen microphone after a restart");
  });

  it("a proposal that needs no approval starts by itself; one above the level still asks", async () => {
    state.projects[0].mode = 2;
    for (const p of state.proposals) if (p.id === "p-mic" || p.id === "p-sync") p.needs_seal = false;
    renderView();
    await screen.findByTestId("folio-project");
    // Level 3 work still needs the person; the fix comes next by itself.
    expect(groupKeys("needs")).toEqual(["review:r-paste", "proposal:p-sync"]);
    expect(groupKeys("ideas")).toContain("proposal:p-mic");
    const mic = openRow("proposal:p-mic");
    expect(within(mic).getByTestId("folio-starts-itself")).toBeTruthy();
    expect(within(mic).queryByTestId("folio-seal")).toBeNull();
    expect(within(openRow("proposal:p-sync")).getByTestId("folio-seal")).toBeTruthy();
  });

  it("adds the person's own idea from the field at the top and asks for new work", async () => {
    renderView();
    const field = (await screen.findByTestId("folio-idea-text")) as HTMLTextAreaElement;
    expect(field.getAttribute("placeholder")).toBe("Describe an idea for this project\u2026");
    // An empty field is not sent.
    expect((screen.getByTestId("folio-idea-send") as HTMLButtonElement).disabled).toBe(true);
    fireEvent.submit(screen.getByTestId("folio-idea-form"));
    expect(writes()).toEqual([]);
    // Shift+Enter starts a new line; Enter sends. The first line is the title, the whole text the order.
    fireEvent.change(field, { target: { value: "Dark mode for the export\nThe exported page follows the theme." } });
    fireEvent.keyDown(field, { key: "Enter", shiftKey: true });
    expect(writes()).toEqual([]);
    fireEvent.keyDown(field, { key: "Enter" });
    await waitFor(() =>
      expect(calls).toContainEqual({
        url: "/api/folio/proposals",
        method: "POST",
        body: {
          project: "harbor-notes",
          title: "Dark mode for the export",
          prompt: "Dark mode for the export\nThe exported page follows the theme.",
        },
      }),
    );
    expect((await screen.findByTestId("folio-idea-added")).getAttribute("role")).toBe("status");
    expect(field.value).toBe("");
    await waitFor(() => expect(groupKeys("needs")).toContain("proposal:p-own"));

    fireEvent.click(screen.getByTestId("folio-scout"));
    expect((await screen.findByTestId("folio-scout-sent")).textContent).toContain("Nova is reading the project.");
    expect(calls).toContainEqual({ url: "/api/folio/scout", method: "POST", body: { project: "harbor-notes" } });
  });

  it("says a failed idea under the field, never in a toast", async () => {
    failing = { "/api/folio/proposals": [500, "The idea could not be saved."] };
    renderView();
    const field = await screen.findByTestId("folio-idea-text");
    fireEvent.change(field, { target: { value: "Dark mode for the export" } });
    fireEvent.click(screen.getByTestId("folio-idea-send"));
    expect((await screen.findByRole("alert")).textContent).toBe("The idea could not be saved.");
    expect((field as HTMLTextAreaElement).value).toBe("Dark mode for the export");
    expect(useEventStore.getState().toasts).toEqual([]);
  });
});

describe("work in hand", () => {
  it("shows where the run stands in the loop and its journal, with the nudges", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const run = within(openRow("work:r-search")).getByTestId("folio-run-building");
    expect(run.textContent).toContain("Search finds notes with accents");
    const steps = [...within(run).getByTestId("folio-loop").querySelectorAll("li")];
    expect(steps.map((step) => `${step.dataset.step}:${step.dataset.state}`)).toEqual([
      "observe:done",
      "hypothesize:done",
      "experiment:now",
      "verify:ahead",
      "learn:ahead",
    ]);
    expect(within(run).getByTestId("folio-run-stage").textContent).toBe("The coding agent is writing.");
    expect(within(run).getByTestId("folio-run-nudges").textContent).toBe("times Nova kept the agent going: 2");
    const lines = [...within(run).getByTestId("folio-journal").querySelectorAll("li")];
    expect(lines).toHaveLength(6);
    expect(lines.filter((line) => line.dataset.kind === "nudge")).toHaveLength(2);
    expect(lines[3].textContent).toContain("Kept it going");
    expect(lines[3].textContent).toContain("Told it to finish the search index too.");
    expect(lines[2].textContent).toContain("Answered the agent");
    // The lines read in the order they were written.
    expect(lines[0].textContent).toContain("A clean copy of the project is ready.");
  });

  it("stops a run that has no coding thread yet", async () => {
    state.runs.find((run) => run.id === "r-search")!.thread = "";
    renderView();
    await screen.findByTestId("folio-project");
    const run = within(openRow("work:r-search")).getByTestId("folio-run-building");
    expect(within(run).queryByTestId("folio-open-thread")).toBeNull();
    fireEvent.click(within(run).getByTestId("folio-stop"));
    await waitFor(() => expect(writes()).toEqual(["POST /api/folio/runs/r-search/stop"]));
    // Its row has left the work in hand, so the detail gives way to the list.
    await waitFor(() => expect(screen.queryByTestId("folio-pane")).toBeNull());
    expect(rowKeys()).not.toContain("work:r-search");
    expect(rowKeys()).toContain("past:run:r-search");
  });

  it("stops a run that has a coding thread from its detail, where its thread link stands beside the stop", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const run = within(openRow("work:r-search")).getByTestId("folio-run-building");
    expect(useEventStore.getState().activeSection).toBe("folio");
    expect(within(run).getByTestId("folio-open-thread")).toBeTruthy();
    fireEvent.click(within(run).getByTestId("folio-stop"));
    await waitFor(() => expect(writes()).toEqual(["POST /api/folio/runs/r-search/stop"]));
    await waitFor(() => expect(screen.queryByTestId("folio-pane")).toBeNull());
    expect(rowKeys()).toContain("past:run:r-search");
  });

  it("opens the agent's thread in the Agentic IDE from the run's detail", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    fireEvent.click(within(openRow("work:r-search")).getByTestId("folio-open-thread"));
    expect(useEventStore.getState().activeSection).toBe("agentic-ide");
    expect(useIdeThreadsStore.getState().layout).toBe("threads");
    expect(threadOpen()).toBe("thread-search");
    useEventStore.setState({ activeSection: "folio" });
  });
});

describe("a run in review", () => {
  it("on GitHub redirects straight to the pull request in the Pull request tab", async () => {
    vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
    usePullRequestPanelStore.setState({ current: null });
    try {
      renderView();
      await screen.findByTestId("folio-project");
      fireEvent.click(rowOf("review:r-paste"));
      expect(screen.queryByTestId("folio-pane")).toBeNull();
      expect(useEventStore.getState().activeSection).toBe("agentic-ide");
      expect(usePullRequestPanelStore.getState().current).toEqual(pullRequestOfUrl("https://github.com/example/harbor-notes/pull/231"));
      expect(useIdeSidePanelStore.getState().tabs).toContain("pull-request");
      // A GitHub review needs no local diff fetch.
      expect(calls.some((c) => c.url.endsWith("/diff"))).toBe(false);
    } finally {
      usePullRequestPanelStore.setState({ current: null });
      useEventStore.setState({ activeSection: "folio" });
    }
  });

  it("approves a local PR, which merges the branch", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    fireEvent.click(screen.getAllByTestId("folio-tab").find((tab) => tab.dataset.project === "tide-table")!);
    const run = within(openRow("review:r-units")).getByTestId("folio-run-review");
    fireEvent.click(within(run).getByTestId("folio-approve"));
    await waitFor(() => expect(writes()).toEqual(["POST /api/folio/runs/r-units/approve"]));
    // Decided: the detail gives way to the list, and the work stands in the history.
    await waitFor(() => expect(screen.queryByTestId("folio-pane")).toBeNull());
    expect(groupKeys("past")).toContain("past:run:r-units");
  });

  it("sends a request for changes as an order to the coding agent", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    fireEvent.click(screen.getAllByTestId("folio-tab").find((tab) => tab.dataset.project === "tide-table")!);
    const run = within(openRow("review:r-units")).getByTestId("folio-run-review");
    fireEvent.click(within(run).getByTestId("folio-changes-open"));
    fireEvent.change(within(run).getByTestId("folio-changes-text"), { target: { value: "Use the exact conversion factor." } });
    fireEvent.click(within(run).getByTestId("folio-changes-send"));
    await waitFor(() =>
      expect(calls).toContainEqual({
        url: "/api/folio/runs/r-units/changes",
        method: "POST",
        body: { text: "Use the exact conversion factor." },
      }),
    );
    await waitFor(() => expect(screen.queryByTestId("folio-changes-form")).toBeNull());
  });

  it("rejects only after the person has confirmed it", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    fireEvent.click(screen.getAllByTestId("folio-tab").find((tab) => tab.dataset.project === "tide-table")!);
    const run = within(openRow("review:r-units")).getByTestId("folio-run-review");
    fireEvent.click(within(run).getByTestId("folio-reject-open"));
    expect(within(run).getByTestId("folio-reject-confirm").textContent).toContain("Reject this work? Its branch is deleted.");
    expect(writes()).toEqual([]);
    fireEvent.click(within(run).getByTestId("folio-reject"));
    await waitFor(() => expect(writes()).toEqual(["POST /api/folio/runs/r-units/reject"]));
  });

  it("of a project that is not on GitHub renders a full local PR UI with Conversation, Commits and Files changed", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    fireEvent.click(screen.getAllByTestId("folio-tab").find((tab) => tab.dataset.project === "tide-table")!);
    const page = screen.getByTestId("folio-project");
    expect(page.dataset.project).toBe("tide-table");
    // Mode 2 on a local project stops at a branch, and its switch says so.
    expect(screen.getByTestId("folio-mode-2").getAttribute("title")).toContain("stops at a local branch");
    const run = within(openRow("review:r-units")).getByTestId("folio-run-review");
    expect(run.dataset.host).toBe("local");
    expect(within(run).getByTestId("folio-local-pr")).toBeTruthy();
    expect(within(run).getByTestId("folio-local-note").textContent).toContain("folio/height-in-feet");
    expect(within(run).queryByTestId("folio-pr")).toBeNull();
    // Conversation tab: summary, tests and critic objection are visible.
    expect(within(run).getByTestId("folio-critic").dataset.verdict).toBe("object");
    expect(within(run).getByTestId("folio-critic").textContent).toContain("The factor 3.28 is rounded too early.");
    expect(within(run).getByTestId("folio-approve").textContent).toBe("Approve and merge the branch");

    // Commits tab lists commits from the local branch.
    fireEvent.click(within(run).getByTestId("folio-local-pr-tab-commits"));
    const commits = await within(run).findByTestId("folio-local-pr-commits");
    expect(commits.textContent).toContain("feat(tide): display height in metres and feet");
    expect(commits.textContent).toContain("9b7e4d1");

    // Files changed tab shows file sidebar, unified & split diff, filter and viewed checkboxes.
    fireEvent.click(within(run).getByTestId("folio-local-pr-tab-files"));
    const diff = await within(run).findByTestId("folio-diff");
    expect(calls.map((c) => c.url)).toContain("/api/folio/runs/r-units/diff");
    const files = within(diff).getAllByTestId("folio-diff-file");
    expect(files).toHaveLength(2);
    expect(files[0].textContent).toContain("tide/format.py");
    expect(files[1].textContent).toContain("tests/test_format.py");

    const codeBlocks = within(diff).getAllByTestId("folio-diff-code");
    expect(codeBlocks[0].dataset.diffMode).toBe("unified");
    const lines = [...codeBlocks[0].querySelectorAll("[data-kind]")] as HTMLElement[];
    expect(lines.filter((line) => line.dataset.kind === "add")).toHaveLength(6);
    expect(lines.filter((line) => line.dataset.kind === "del")).toHaveLength(2);
    const removed = lines.find((line) => line.dataset.kind === "del")!;
    expect([...removed.querySelectorAll('[data-cell="no"]')].map((cell) => cell.textContent)).toEqual(["15", ""]);
    const added = lines.find((line) => line.dataset.kind === "add")!;
    expect([...added.querySelectorAll('[data-cell="no"]')].map((cell) => cell.textContent)).toEqual(["", "15"]);

    // Switch to Split side-by-side diff mode.
    fireEvent.click(within(run).getByTestId("folio-local-pr-diff-split"));
    expect(within(diff).getAllByTestId("folio-diff-code")[0].dataset.diffMode).toBe("split");
    expect(within(diff).getAllByTestId("folio-split-row").length).toBeGreaterThan(0);

    // Mark the first file viewed: updates the progress counter.
    const viewedBoxes = within(diff).getAllByTestId("folio-local-pr-viewed");
    fireEvent.click(viewedBoxes[0]);
    expect(within(run).getByTestId("folio-local-pr-viewed-count").textContent).toBe("1 / 2 viewed");

    // Filter files by path substring.
    fireEvent.change(within(run).getByTestId("folio-local-pr-file-filter"), { target: { value: "test_format" } });
    expect(within(diff).getAllByTestId("folio-diff-file")).toHaveLength(1);
    expect(within(diff).getByTestId("folio-diff-file").textContent).toContain("tests/test_format.py");
  });
});

describe("the history, the checks and the lessons", () => {
  it("keeps failed attempts visible, struck through, with their note, though the run has a thread", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    // Newest first.
    expect(groupKeys("past")).toEqual([
      "past:run:r-dates",
      "past:run:r-cache",
      "past:run:r-older-7",
      "past:proposal:p-theme",
      "past:run:r-older-6",
      "past:run:r-older-5",
    ]);
    // In the row the state is the icon and a word in the line of facts.
    expect(within(rowOf("past:run:r-cache")).getByTestId("folio-row-title").textContent).toBe("Failed: Cache the rendered preview");
    expect(within(rowOf("past:run:r-dates")).getByTestId("folio-row-title").textContent).toBe("Merged: Sort notes by the day they were written");
    // A run without a PR (failed before PR) opens its entry here, so Folio's note on why it failed is read.
    expect(state.runs.find((run) => run.id === "r-cache")!.thread).not.toBe("");
    const failed = within(openRow("past:run:r-cache")).getByTestId("folio-chronicle-entry");
    expect(useEventStore.getState().activeSection).toBe("folio");
    expect(failed.querySelector("s")?.textContent).toBe("Cache the rendered preview");
    expect(within(failed).getByTestId("folio-chronicle-note").textContent).toBe(
      "The second opening was 1.4 times faster, not five times. The hypothesis did not hold, so nothing was merged.",
    );
    expect(failed.textContent).toContain("failed");
    expect(within(failed).getByTestId("folio-open-thread")).toBeTruthy();
  });

  it("shows a run the agent declined as a result of its own, not struck through like a failure", async () => {
    const failed = state.runs.find((run) => run.id === "r-cache")!;
    const tried = state.proposals.find((proposal) => proposal.id === "p-cache")!;
    state.runs.push({
      ...failed,
      id: "r-notes",
      proposal: "p-notes",
      state: "declined",
      stage: "done",
      note: "The file holds these words as search patterns of a stub detector, not as open notes.",
      updated_ms: Date.now() - 60_000,
    });
    state.proposals.push({ ...tried, id: "p-notes", title: "Work through the 4 open notes in checks.py", state: "declined", run: "r-notes" });
    renderView();
    await screen.findByTestId("folio-project");
    expect(groupKeys("past")).toEqual([
      "past:run:r-notes",
      "past:run:r-dates",
      "past:run:r-cache",
      "past:run:r-older-7",
      "past:proposal:p-theme",
      "past:run:r-older-6",
    ]);
    const declined = within(openRow("past:run:r-notes")).getByTestId("folio-chronicle-entry");
    expect(declined.dataset.outcome).toBe("declined");
    expect(declined.querySelector("s")).toBeNull();
    expect(declined.textContent).toContain("Work through the 4 open notes in checks.py");
    expect(declined.textContent).toContain("declined by the agent");
    expect(within(declined).getByTestId("folio-chronicle-declined").textContent).toBe("The agent changed nothing and said why:");
    expect(declined.textContent).toContain("search patterns of a stub detector, not as open notes.");
    // A failure beside it is still struck through.
    const failure = within(openRow("past:run:r-cache")).getByTestId("folio-chronicle-entry");
    expect(failure.querySelector("s")?.textContent).toBe("Cache the rendered preview");
  });

  it("lists the reusable checks with their tally, and the lessons", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    // Each check and each lesson is a row of its own under what it learned.
    const check = rowOf("check:c-tests");
    expect(within(check).getByTestId("folio-row-title").textContent).toBe("Check: The tests were run, not only written");
    expect(within(check).getByTestId("folio-row-meta").textContent).toBe("passed 6, failed 1");
    expect(within(rowOf("check:c-lock")).getByTestId("folio-row-meta").textContent).toContain("passed");
    expect(within(rowOf("lesson:l-1")).getByTestId("folio-row-title").textContent).toMatch(/^Lesson: ./);
    // A row opens its own entry, and only that one.
    const lesson = openRow("lesson:l-1");
    expect(within(lesson).getAllByTestId("folio-lesson").map((entry) => entry.dataset.lesson)).toEqual(["l-1"]);
    expect(within(lesson).getByRole("heading").textContent).toBe(state.lessons[0].text);
    expect(lesson.textContent).not.toContain(state.lessons[1].text);
    const pane = openRow("check:c-tests");
    const checks = within(pane).getAllByTestId("folio-check");
    expect(checks.map((check) => check.dataset.check)).toEqual(["c-tests"]);
    expect(within(pane).getByRole("heading").textContent).toBe("The tests were run, not only written");
    expect(checks[0].textContent).toContain("npm test -- --run");
    expect(checks[0].textContent).toContain("applies: every run that changes a file under src/");
    expect(checks[0].textContent).toContain("from: run r-paste");
    expect(within(checks[0]).getByTestId("folio-check-tally").textContent).toBe("passed 6, failed 1");
    expect(pane.textContent).not.toContain("The lock file changes only with the package list");
    expect(pane.textContent).not.toContain(state.lessons[0].text);
    const archived = within(openRow("check:c-lock")).getByTestId("folio-check");
    expect(archived.dataset.state).toBe("archived");
    expect(archived.textContent).toContain("archived");
  });
});

describe("the goals it set itself and what it knows about its work", () => {
  it("lists them as rows under what it learned, with the counts in words", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const goal = rowOf("goal:g-level");
    expect(within(goal).getByTestId("folio-row-title").textContent).toBe("Open: Reach level 3");
    // A goal's line is facts that end with its time, like every other row: how it ended, how far
    // its window is counted. Its sentences stand in its detail.
    const line = (key: string) => [
      within(rowOf(key)).getByTestId("folio-row-facts").textContent,
      within(rowOf(key)).getByTestId("folio-row-when").textContent,
    ];
    expect(line("goal:g-level")).toEqual(["2 of 5 runs", " \u00b7 created 3 days ago"]);
    expect(line("goal:g-source")).toEqual(["1 of 4 proposals", expect.stringMatching(/^ \u00b7 created /)]);
    expect(line("goal:g-nudges")).toEqual(["Met \u00b7 5 of 5 runs", expect.stringMatching(/^ \u00b7 updated /)]);
    expect(line("goal:g-first")).toEqual(["Missed \u00b7 5 of 5 runs", expect.stringMatching(/^ \u00b7 updated /)]);
    expect(within(goal).getByTestId("folio-row-meta").textContent).not.toContain("so far");
    // What it knows: one row for each kind of work and level, its state as the icon and its counts as the line.
    const fix = rowOf("cell:scout:fix:1");
    expect(within(fix).getByTestId("folio-row-title").textContent).toBe("Fix \u00b7 level 1 work");
    expect(within(fix).getByTestId("folio-row-meta").textContent).toBe("Learning \u00b7 8 runs \u00b7 updated 2 days ago");
    // Its last runs are named in its detail, not drawn in the row.
    expect(within(fix).queryByTestId("folio-cell-marks")).toBeNull();
    expect(fix.querySelectorAll("svg")).toHaveLength(1);
    // One run so far, and no claim about getting better.
    const prototype = rowOf("cell:scout:prototype:3");
    expect(within(prototype).getByTestId("folio-row-meta").textContent).toBe("Too few runs: 1 of 8 \u00b7 updated 4 days ago");
    // No legend on the page, and no percentage anywhere.
    expect(screen.queryByTestId("folio-cell-legend")).toBeNull();
    expect(screen.getByTestId("folio-group-learned").textContent).not.toContain("%");
  });

  it("ends every row's line with its time, which the facts give way to on a narrow window", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    rowKeys();
    const rows = screen.getAllByTestId("folio-row");
    // Research has no time in the contract, a check neither: every other row has one.
    const timed = rows.filter((row) => !["research", "check"].includes(row.dataset.type ?? ""));
    expect(new Set(timed.map((row) => row.dataset.type))).toEqual(new Set(["review", "proposal", "work", "past", "goal", "cell", "source", "lesson"]));
    for (const row of timed) {
      const meta = within(row).getByTestId("folio-row-meta");
      const when = within(row).getByTestId("folio-row-when");
      expect(meta.lastElementChild, row.dataset.key).toBe(when);
      // The time keeps its width; only the facts before it are cut, with an ellipsis.
      expect(when.className).toContain("shrink-0");
      expect(when.textContent).toMatch(/(created|updated) /);
      const facts = within(row).queryByTestId("folio-row-facts");
      if (facts) {
        expect(facts.className).toContain("min-w-0");
        expect(facts.className).toContain("truncate");
        expect(when.textContent!.startsWith(" · ")).toBe(true);
      }
      expect(meta.className).toContain("min-w-0");
    }
  });

  it("opens each goal by itself, as a sentence with its baseline, its progress in counts and its result", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    /** The one goal a row's detail shows. */
    const goalOf = (key: string) => {
      const pane = openRow(key);
      const shown = within(pane).getAllByTestId("folio-goal");
      expect(shown).toHaveLength(1);
      expect(pane.textContent).not.toContain("%");
      return shown[0];
    };
    const level = goalOf("goal:g-level");
    expect(level.dataset.goal).toBe("g-level");
    expect(within(level).getByRole("heading", { level: 2 }).textContent).toBe("Reach level 3");
    expect(level.textContent).toContain("Goals Nova set itself");
    expect(level.textContent).toContain("At least 3 of the next 5 level-2 runs are merged unchanged.");
    expect(within(level).getByTestId("folio-goal-progress-title").textContent).toBe("2 of 5 runs so far, 1 of them merged unchanged.");
    expect(within(level).getByTestId("folio-goal-baseline-title").textContent).toBe(
      "When it was set: 2 of the last 5 level-2 runs merged unchanged.",
    );
    expect(within(level).getByTestId("folio-goal-state").textContent).toBe("Open");
    // The other goals are not in it.
    expect(level.textContent).not.toContain("Propose better work");
    expect(level.textContent).not.toContain("Need fewer follow-up orders");

    const source = goalOf("goal:g-source");
    expect(within(source).getByRole("heading", { level: 2 }).textContent).toBe("Propose better work");
    expect(source.textContent).toContain("At most 1 of the next 4 proposals from this source (an idea of Nova) are declined or discarded.");
    expect(within(source).getByTestId("folio-goal-progress-title").textContent).toBe("1 of 4 proposals so far, 1 of them declined or discarded.");
    expect(within(source).getByTestId("folio-goal-baseline-title").textContent).toBe(
      "When it was set: 3 of its last 4 proposals declined or discarded.",
    );

    // A settled goal stays, with the numbers it was judged by.
    const nudges = goalOf("goal:g-nudges");
    expect(within(nudges).getByRole("heading", { level: 2 }).textContent).toBe("Need fewer follow-up orders");
    expect(within(nudges).getByTestId("folio-goal-state").textContent).toBe("Met");
    expect(within(nudges).getByTestId("folio-goal-progress-title").textContent).toBe("The median over 5 runs was 1.");
    expect(within(nudges).getByTestId("folio-goal-baseline-title").textContent).toBe("When it was set: a median of 3 over the last 5 runs.");
    expect(nudges.textContent).toMatch(/judged /);
    const first = goalOf("goal:g-first");
    expect(within(first).getByTestId("folio-goal-state").textContent).toBe("Missed");
    expect(within(first).getByTestId("folio-goal-progress-title").textContent).toBe("2 of 5 runs were merged unchanged.");
    expect(within(first).getByTestId("folio-goal-baseline-title").textContent).toBe("When it was set, no such run had finished here.");
  });

  it("reads a goal as a bet in rows: why, what it expected, each place of its window, its guardrail and what counts toward it", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const level = within(openRow("goal:g-level")).getByTestId("folio-goal");
    const title = (testid: string) => within(level).getByTestId(`${testid}-title`).textContent;
    expect(title("folio-goal-trigger")).toBe("The runs here were not yet good enough for the next level.");
    expect(title("folio-goal-bet")).toBe("Expected: 2 of 5");
    expect(within(level).getByTestId("folio-goal-bet-meta").textContent).toBe("So far here: 4 of 9");
    // Five places: the two it counted, the newest first, then three that wait.
    const slots = within(level).getAllByTestId("folio-goal-slot");
    expect(slots.map((slot) => `${slot.dataset.place}:${slot.dataset.filled}`)).toEqual(["2:true", "1:true", "3:false", "4:false", "5:false"]);
    expect(within(slots[0]).getByTestId("folio-goal-slot-title").textContent).toBe("Sort notes by the day they were written");
    expect(within(slots[0]).getByTestId("folio-goal-slot-meta").textContent).toMatch(/^Merged after you changed it \u00b7 /);
    expect(within(slots[2]).getByTestId("folio-goal-slot-title").textContent).toBe("Waits for run 3 of 5");
    expect(within(slots[2]).queryByRole("button")).toBeNull();
    const [rail] = within(level).getAllByTestId("folio-goal-guardrail");
    expect(within(rail).getByTestId("folio-goal-guardrail-title").textContent).toBe("Follow-up orders per run: judged at the end");
    expect(within(rail).getByTestId("folio-goal-guardrail-meta").textContent).toBe(
      "before: a median of 1 over 5 \u00b7 now: a median of 1 over 2",
    );
    // What it changes now: how many of the waiting proposals count toward it, in one row; the
    // proposals themselves stand in "Needs you" and are not listed a second time.
    expect(title("folio-goal-effect")).toBe("Counts toward it: every level-2 run");
    expect(within(level).queryByTestId("folio-goal-next")).toBeNull();
    expect(within(level).getByTestId("folio-goal-effect-meta").textContent).toBe("1 of 3 waiting proposals count toward it");
    // A filled place opens its run's entry of the history, over the list.
    fireEvent.click(within(within(screen.getByTestId("folio-pane")).getAllByTestId("folio-goal-behind")[0]).getByRole("button"));
    const entry = within(screen.getByTestId("folio-pane")).getByTestId("folio-chronicle-entry");
    expect(entry.textContent).toContain("Stop the sidebar from jumping on resize");
    // No chart, no percentage, no box inside a row.
    expect(screen.queryByRole("img")).toBeNull();
    expect(screen.getByTestId("folio-pane").textContent).not.toContain("%");
  });

  it("pins a goal so it stands first, and locks an open one, from the person at the window", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    // What it learned stands newest first, whatever it is; a pinned goal stands before all of it.
    const firstLearned = () => groupKeys("learned")[0];
    expect(firstLearned()).toBe("source:scout");
    const first = within(openRow("goal:g-first")).getByTestId("folio-goal");
    // A goal that ended can be pinned, never locked or given up.
    expect(within(first).queryByTestId("folio-goal-lock")).toBeNull();
    expect(within(first).queryByTestId("folio-goal-not-this-one")).toBeNull();
    fireEvent.click(within(first).getByTestId("folio-goal-pin"));
    await waitFor(() => expect(writes()).toEqual(["PUT /api/folio/goals/g-first"]));
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ pinned: true });
    await waitFor(() => expect(within(screen.getByTestId("folio-pane")).getByTestId("folio-goal-pin").getAttribute("aria-pressed")).toBe("true"));
    wholeList();
    expect(firstLearned()).toBe("goal:g-first");
    const pinned = rowOf("goal:g-first");
    expect(within(pinned).getByTestId("folio-row-mark").textContent).toBe("Pinned");
    // Locking an open goal says so on its button.
    const level = within(openRow("goal:g-level")).getByTestId("folio-goal");
    fireEvent.click(within(level).getByTestId("folio-goal-lock"));
    await waitFor(() => expect(writes()).toEqual(["PUT /api/folio/goals/g-first", "PUT /api/folio/goals/g-level"]));
    await waitFor(() => expect(within(screen.getByTestId("folio-pane")).getByTestId("folio-goal-lock").textContent).toBe("Unlock"));
  });

  it("gives a goal up with the person's reason, in place, and it leaves no lesson", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    wholeList();
    const lessonsBefore = groupKeys("learned").filter((key) => key?.startsWith("lesson:")).length;
    expect(lessonsBefore).toBe(2);
    const level = () => within(screen.getByTestId("folio-pane")).getByTestId("folio-goal");
    openRow("goal:g-level");
    fireEvent.click(within(level()).getByTestId("folio-goal-not-this-one"));
    // No dialog: the reason is asked for in place, and nothing is sent without one.
    expect(screen.queryByRole("dialog")).toBeNull();
    const give = within(level()).getByTestId("folio-goal-give-up") as HTMLButtonElement;
    expect(give.disabled).toBe(true);
    fireEvent.change(within(level()).getByTestId("folio-goal-reason"), { target: { value: "  Level 2 is not   what matters now " } });
    fireEvent.click(give);
    await waitFor(() => expect(writes()).toEqual(["POST /api/folio/goals/g-level/give-up"]));
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ reason: "Level 2 is not what matters now" });
    await waitFor(() => expect(level().dataset.state).toBe("given_up"));
    expect(within(level()).getByTestId("folio-goal-reason-title").textContent).toBe("Not this one, you said: Level 2 is not what matters now");
    expect(within(level()).getByTestId("folio-goal-rests-title").textContent).toMatch(/^Goals of this kind rest here until /);
    expect(within(level()).queryByTestId("folio-goal-lesson")).toBeNull();
    // Only pinning is left for a goal that ended.
    expect(within(level()).queryByTestId("folio-goal-not-this-one")).toBeNull();
    wholeList();
    expect(groupKeys("learned").filter((key) => key?.startsWith("lesson:"))).toHaveLength(lessonsBefore);
  });

  it("says a refused control beside it, never in a toast", async () => {
    failing["/api/folio/goals/g-level/give-up"] = [403, "Only the person at the app's window can do this."];
    renderView();
    await screen.findByTestId("folio-project");
    const level = within(openRow("goal:g-level")).getByTestId("folio-goal");
    fireEvent.click(within(level).getByTestId("folio-goal-not-this-one"));
    fireEvent.change(within(level).getByTestId("folio-goal-reason"), { target: { value: "Not now" } });
    fireEvent.click(within(level).getByTestId("folio-goal-give-up"));
    const error = await within(level).findByTestId("folio-goal-control-error");
    expect(error.textContent).toContain("Only the person at the app's window can do this.");
    expect(useEventStore.getState().toasts).toEqual([]);
    // The form stays, with the reason, so it can be sent again.
    expect((within(level).getByTestId("folio-goal-reason") as HTMLInputElement).value).toBe("Not now");
  });

  it("marks the one kind of work an open goal's newest run lies in, with one quiet mark at the row's right", async () => {
    // An open goal for level 1 whose runs lie in "fix, level 1"; "feature, level 1" counts toward
    // it too, but holds none of its runs: only the cell "fix, level 1" is framed.
    Object.assign(state.goals.find((goal) => goal.id === "g-level")!, { subject: "1" });
    const fix = state.record[0].cells[0];
    state.record[0].cells.push({ ...fix, kind: "feature", last: [{ id: "r-feature", outcome: "clean", at_ms: Date.now() - 3 * 86_400_000 }] });
    renderView();
    await screen.findByTestId("folio-project");
    wholeList();
    const framed = rowOf("cell:scout:fix:1");
    expect(within(framed).getAllByTestId("folio-row-mark")).toHaveLength(1);
    expect(within(framed).getByTestId("folio-row-mark").textContent).toBe("An open goal counts this work: Reach level 2");
    expect(within(rowOf("cell:scout:feature:1")).queryByTestId("folio-row-mark")).toBeNull();
    expect(within(rowOf("cell:scout:prototype:3")).queryByTestId("folio-row-mark")).toBeNull();
  });

  it("says a median over no run only as how many runs are in", async () => {
    const open = state.goals.find((goal) => goal.id === "g-nudges")!;
    Object.assign(open, { state: "open", settled_ms: 0, progress: { counted: 0, value: 0 } });
    renderView();
    await screen.findByTestId("folio-project");
    const goal = within(openRow("goal:g-nudges")).getByTestId("folio-goal");
    expect(goal.dataset.goal).toBe("g-nudges");
    expect(within(goal).getByTestId("folio-goal-progress-title").textContent).toBe("0 of 5 runs so far.");
    open.progress = { counted: 2, value: 1.5 };
    await client.invalidateQueries({ queryKey: folioKeys.all });
    await waitFor(() => {
      const again = within(screen.getByTestId("folio-pane")).getByTestId("folio-goal");
      expect(within(again).getByTestId("folio-goal-progress-title").textContent).toBe("2 of 5 runs so far, with a median of 1.5.");
    });
  });

  it("names the source of a kind of work only where another source shares its kind and level", async () => {
    const [fix] = state.record[0].cells;
    state.record[0].cells.push({
      ...fix,
      source: "issue",
      settled: 1,
      clean: 0,
      corrected: 0,
      declined: 0,
      failed: 1,
      progress: { verdict: "too_few", settled: 1, needed: 8, recent: null, before: null },
      last: [{ id: "r-issue-1", outcome: "failed", at_ms: Date.now() - 3 * 86_400_000 }],
    });
    renderView();
    await screen.findByTestId("folio-project");
    const title = (key: string) => within(rowOf(key)).getByTestId("folio-row-title").textContent;
    expect(title("cell:scout:fix:1")).toBe("Fix \u00b7 level 1 work \u00b7 found while reading the code");
    expect(title("cell:issue:fix:1")).toBe("Fix \u00b7 level 1 work \u00b7 from an open issue");
    // A kind and level no other source shares is named without its source.
    expect(title("cell:scout:prototype:3")).toBe("Prototype \u00b7 level 3 work");
    const shared = within(openRow("cell:issue:fix:1")).getByTestId("folio-cell");
    expect(within(shared).getByRole("heading", { level: 2 }).textContent).toBe("Fix \u00b7 level 1 work \u00b7 from an open issue");
    const alone = within(openRow("cell:scout:prototype:3")).getByTestId("folio-cell");
    expect(alone.textContent).toContain("What it knows about its work \u00b7 found while reading the code");
  });

  it("counts how the runs of each kind of work ended, and says the learning progress in counts", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const first = within(openRow("cell:scout:fix:1")).getByTestId("folio-cell");
    expect(within(first).getByRole("heading", { name: "Fix \u00b7 level 1 work" })).toBeTruthy();
    expect(first.textContent).toContain("What it knows about its work");
    expect(first.textContent).toContain("found while reading the code");
    expect(within(first).getByTestId("folio-cell-counts").textContent).toBe(
      "8 runs: 5 merged unchanged, 2 merged after you changed it, 1 declined by the agent",
    );
    expect(within(first).getByTestId("folio-cell-progress").textContent).toBe(
      "Getting better: 3 of the last 4 runs merged unchanged, 2 of the 4 before.",
    );
    expect(first.textContent).toContain("follow-up orders per run, median: 1");
    expect(within(first).getByTestId("folio-cell-state").textContent).toBe("Learning");
    // The detail is this kind of work alone: no legend, and the sources are rows of their own.
    const pane = screen.getByTestId("folio-pane");
    expect(within(pane).queryByTestId("folio-cell-legend")).toBeNull();
    expect(within(pane).queryByTestId("folio-source")).toBeNull();
    expect(pane.textContent).not.toContain("Where the proposals come from");
    // With too few runs the page says so, with the number of runs, and claims nothing.
    const second = within(openRow("cell:scout:prototype:3")).getByTestId("folio-cell");
    expect(within(second).getByTestId("folio-cell-state").textContent).toBe("Too few runs: 1 of 8");
    expect(within(second).getByTestId("folio-cell-counts").textContent).toBe("1 run: 1 failed");
    const few = within(second).getByTestId("folio-cell-progress");
    expect(few.dataset.verdict).toBe("too_few");
    expect(few.textContent).toBe("Too few runs to say whether it is getting better: 1 of the 8 needed.");
    expect(second.textContent).not.toContain("%");
  });

  it("a kind of work names its last runs, and each one opens its entry of the history over the list", async () => {
    useIdeThreadsStore.setState({ selection: { projectId: "", sessionId: null } });
    renderView();
    await screen.findByTestId("folio-project");
    const lines = () => within(openRow("cell:scout:fix:1")).getAllByTestId("folio-cell-run");
    // Five runs, the newest first, each named by its work: the page holds every run a kind of work names.
    expect(lines().map((line) => `${line.dataset.run}:${line.dataset.outcome}`)).toEqual([
      "r-dates:clean",
      "r-older-7:clean",
      "r-older-6:corrected",
      "r-older-5:clean",
      "r-older-4:declined",
    ]);
    expect(lines().map((line) => line.querySelectorAll("button").length)).toEqual([1, 1, 1, 1, 1]);
    // A run with a GitHub PR opens that PR directly in the Pull request tab.
    vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
    usePullRequestPanelStore.setState({ current: null });
    try {
      fireEvent.click(within(lines()[0]).getByRole("button", { name: /Sort notes by the day they were written/ }));
      expect(useEventStore.getState().activeSection).toBe("agentic-ide");
      expect(usePullRequestPanelStore.getState().current).toEqual(pullRequestOfUrl(state.runs.find((run) => run.id === "r-dates")!.pr!.url));
    } finally {
      usePullRequestPanelStore.setState({ current: null });
      useEventStore.setState({ activeSection: "folio" });
    }
    // The oldest of them (no PR): the agent's reason for declining it is read in Folio.
    fireEvent.click(within(lines()[4]).getByRole("button", { name: /Remove the unused export helper/ }));
    const declined = within(screen.getByTestId("folio-pane")).getByTestId("folio-chronicle-entry");
    expect(declined.dataset.outcome).toBe("declined");
    expect(declined.textContent).toContain("The helper is used by the print view, so nothing was removed.");
    // And the one run of a kind of work with too few runs.
    const [failed] = within(openRow("cell:scout:prototype:3")).getAllByTestId("folio-cell-run");
    fireEvent.click(within(failed).getByRole("button", { name: /Cache the rendered preview/ }));
    const entry = within(screen.getByTestId("folio-pane")).getByTestId("folio-chronicle-entry");
    expect(entry.dataset.outcome).toBe("failed");
    expect(entry.textContent).toContain("The hypothesis did not hold");
  });

  it("a run an older backend did not send is still named by how it ended, without a link", async () => {
    state.runs = state.runs.filter((run) => run.id !== "r-older-5");
    renderView();
    await screen.findByTestId("folio-project");
    const lines = within(openRow("cell:scout:fix:1")).getAllByTestId("folio-cell-run");
    expect(lines.map((line) => line.querySelectorAll("button").length)).toEqual([1, 1, 1, 0, 1]);
    expect(lines[3].textContent).toBe("Merged unchanged");
  });

  it("a run older than the page's window opens from its kind of work, and the history does not list it", async () => {
    // The backend sends such a run apart from the window: its entry of the history, with the title of its work.
    const older = state.runs.find((run) => run.id === "r-older-4")!;
    state.runs = state.runs.filter((run) => run !== older);
    state.proposals = state.proposals.filter((proposal) => proposal.id !== older.proposal);
    state.named_runs = [{ ...older, title: "Remove the unused export helper" }];
    renderView();
    await screen.findByTestId("folio-project");
    expect(rowKeys()).not.toContain("past:run:r-older-4");
    expect(groupKeys("past")).toContain("past:run:r-older-5");

    const lines = within(openRow("cell:scout:fix:1")).getAllByTestId("folio-cell-run");
    expect(lines.map((line) => line.querySelectorAll("button").length)).toEqual([1, 1, 1, 1, 1]);
    fireEvent.click(within(lines[4]).getByRole("button", { name: /Remove the unused export helper/ }));
    const entry = within(screen.getByTestId("folio-pane")).getByTestId("folio-chronicle-entry");
    expect(entry.dataset.run).toBe("r-older-4");
    expect(entry.dataset.outcome).toBe("declined");
    expect(entry.textContent).toContain("Remove the unused export helper");
    expect(entry.textContent).toContain("The helper is used by the print view, so nothing was removed.");
    // Back on the list, it is still not a row of the history.
    fireEvent.click(screen.getByTestId("folio-back"));
    expect(rowKeys()).not.toContain("past:run:r-older-4");
  });

  it("a run behind a goal that the page's window lacks opens from the goal, and the history does not list it", async () => {
    const older = state.runs.find((run) => run.id === "r-older-5")!;
    state.runs = state.runs.filter((run) => run !== older);
    state.named_runs = [{ ...older, title: "Stop the sidebar from jumping on resize" }];
    renderView();
    await screen.findByTestId("folio-project");
    expect(rowKeys()).not.toContain("past:run:r-older-5");

    const behind = within(within(openRow("goal:g-level")).getByTestId("folio-goal")).getAllByTestId("folio-goal-behind");
    fireEvent.click(within(behind[0]).getByRole("button"));
    const entry = within(screen.getByTestId("folio-pane")).getByTestId("folio-chronicle-entry");
    expect(entry.dataset.run).toBe("r-older-5");
    expect(entry.textContent).toContain("Stop the sidebar from jumping on resize");
  });

  it("lists every source of proposals as a row, and opens each with its counts and its rest", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    // A source that rests says so first.
    const idea = rowOf("source:idea");
    expect(within(idea).getByTestId("folio-row-title").textContent).toBe("Resting: An idea of Nova");
    expect(within(idea).getByTestId("folio-row-meta").textContent).toBe("Resting \u00b7 1 of 4 started \u00b7 updated 20 minutes ago");
    // One that does not rest is a row as well, with how many of its proposals became a run.
    const scout = rowOf("source:scout");
    expect(within(scout).getByTestId("folio-row-title").textContent).toBe("Where the proposals come from: Found while reading the code");
    expect(within(scout).getByTestId("folio-row-meta").textContent).toBe("5 of 6 started \u00b7 updated 4 minutes ago");

    const resting = within(openRow("source:idea")).getAllByTestId("folio-source");
    expect(resting.map((source) => `${source.dataset.source}:${source.dataset.rested}`)).toEqual(["idea:true"]);
    const counts = within(resting[0]).getByTestId("folio-source-counts").textContent;
    for (const part of ["proposed: 4", "started: 1", "declined by the agent: 0", "discarded by you: 3", "merged: 0"]) {
      expect(counts).toContain(part);
    }
    const rest = within(resting[0]).getByTestId("folio-rest");
    expect(rest.getAttribute("role")).toBe("status");
    expect(rest.textContent).toContain("Resting since ");
    expect(rest.textContent).toContain("its last 3 proposals were declined or discarded (declined: 0, discarded: 3)");
    expect(rest.textContent).toContain("Nova starts none of its proposals by itself. You can still approve them.");

    const working = within(openRow("source:scout")).getByTestId("folio-source");
    expect(working.dataset.rested).toBe("false");
    expect(within(working).getByTestId("folio-source-state").textContent).toBe("5 of 6 started");
    expect(within(working).getByTestId("folio-source-counts").textContent).toBe(
      "proposed: 6 \u00b7 started: 5 \u00b7 declined by the agent: 1 \u00b7 discarded by you: 0 \u00b7 merged: 4",
    );
    expect(within(working).queryByTestId("folio-rest")).toBeNull();
    expect(working.textContent).not.toContain("%");
  });

  it("a proposal from a rested source says so and can still be approved", async () => {
    state.projects[0].mode = 2;
    const mic = state.proposals.find((proposal) => proposal.id === "p-mic")!;
    mic.rested = true;
    renderView();
    await screen.findByTestId("folio-project");
    const pane = openRow("proposal:p-mic");
    expect(within(pane).getByTestId("folio-proposal-rested").textContent).toContain("Its source is resting");
    expect(within(pane).getByTestId("folio-seal")).toBeTruthy();
    expect(within(pane).queryByTestId("folio-starts-itself")).toBeNull();
  });

  it("marks a kind of work it masters", async () => {
    Object.assign(state.record[0].cells[0], { mastered: true });
    renderView();
    await screen.findByTestId("folio-project");
    const row = rowOf("cell:scout:fix:1");
    expect(within(row).getByTestId("folio-row-icon").querySelector("[data-glyph]")?.getAttribute("data-glyph")).toBe("mastered");
    expect(within(row).getByTestId("folio-row-meta").textContent).toMatch(/^Mastered \u00b7 /);
    const detail = within(openRow("cell:scout:fix:1")).getByTestId("folio-cell");
    const said = within(detail).getByTestId("folio-cell-state");
    expect(said.textContent).toBe("Mastered");
    // What mastered means is the state's tooltip, not a paragraph of the detail.
    expect(said.getAttribute("title")).toBe("At least four of its last five runs were merged unchanged, the newest of them too.");
    expect(detail.textContent).not.toContain("the newest of them too");
  });

  it("says when a kind of work is being lost or is resting, as the backend sends it", async () => {
    Object.assign(state.record[0].cells[0], { standing: "losing" });
    Object.assign(state.record[0].cells[1], { standing: "resting" });
    renderView();
    await screen.findByTestId("folio-project");
    const states = ["cell:scout:fix:1", "cell:scout:prototype:3"].map(
      (key) => within(rowOf(key)).getByTestId("folio-row-icon").querySelector("[data-glyph]")?.getAttribute("data-glyph"),
    );
    expect(states).toEqual(["losing", "resting"]);
    const said = within(openRow("cell:scout:fix:1")).getByTestId("folio-cell-state");
    expect(said.textContent).toBe("Losing ground");
    expect(said.getAttribute("title")).toBe("Losing ground: it was mastered before one of its last five runs, and is not now.");
    expect(screen.getByTestId("folio-pane").textContent).not.toContain("it was mastered before");
  });

  it("a project without a settled run has no such rows, and its section is not shown", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    fireEvent.click(screen.getAllByTestId("folio-tab").find((tab) => tab.dataset.project === "tide-table")!);
    expect(screen.getByTestId("folio-project").dataset.project).toBe("tide-table");
    expect(rowKeys().filter((key) => /^(goal|cell|source):/.test(key ?? ""))).toEqual([]);
    expect(screen.queryByTestId("folio-group-learned")).toBeNull();
    expect(screen.queryByTestId("folio-group-ideas")).toBeNull();
  });

  it("a project with proposals but no settled run still lists where its proposals come from", async () => {
    const tide = state.record.find((known) => known.project === "tide-table")!;
    const now = Date.now();
    tide.sources = [
      { source: "issue", proposed: 3, started: 0, declined: 0, discarded: 0, merged: 0, at_ms: now - 3 * 3_600_000, rest: null },
      { source: "scout", proposed: 5, started: 1, declined: 0, discarded: 1, merged: 0, at_ms: now - 600_000, rest: null },
    ];
    renderView();
    await screen.findByTestId("folio-project");
    fireEvent.click(screen.getAllByTestId("folio-tab").find((tab) => tab.dataset.project === "tide-table")!);
    expect(groupKeys("learned")).toEqual(["source:scout", "source:issue"]);
    const scout = within(openRow("source:scout")).getByTestId("folio-source");
    expect(within(scout).getByTestId("folio-source-counts").textContent).toBe(
      "proposed: 5 \u00b7 started: 1 \u00b7 declined by the agent: 0 \u00b7 discarded by you: 1 \u00b7 merged: 0",
    );
    const issue = within(openRow("source:issue")).getByTestId("folio-source");
    expect(within(issue).getByTestId("folio-source-counts").textContent).toContain("proposed: 3");
  });
});

describe("the pictures that explain the work", () => {
  it("names a run's pull request in the row, and shows who built it in local or non-PR details", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const row = rowOf("review:r-paste");
    expect(within(row).getByTestId("folio-row-meta").textContent).toContain("#231");
    expect(within(row).getByTestId("folio-row-meta").textContent).not.toContain("pilot");
    // No badge and no chip in a row.
    expect(within(row).queryByTestId("folio-pr-badge")).toBeNull();
    expect(within(row).queryByTestId("folio-agent")).toBeNull();
    // A building run without a PR opens its detail and shows the coding agent mark.
    const pane = openRow("work:r-search");
    expect(within(pane).getByTestId("folio-agent").textContent).toBe("pilot");
  });

  it("explains a proposal at a glance, its experiment as a path, and what building it does", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const pane = openRow("proposal:p-sync");
    const glance = within(pane).getByTestId("folio-glance");
    expect(glance.textContent).toContain("Exploration");
    expect(glance.textContent).toContain("Above the project's level 2");
    const flow = within(pane).getByTestId("folio-hypothesis");
    expect(flow.textContent).toContain("If it holds");
    expect(flow.textContent).toContain("If it does not hold");
    const path = within(pane).getByTestId("folio-build-path");
    expect(path.dataset.mode).toBe("1");
    expect(path.textContent).toContain("pilot writes the change");
    expect(path.textContent).toContain("A pull request waits for you");
  });

  it("ends the path in main when the project goes all the way", async () => {
    state.projects[0].mode = 3;
    renderView();
    await screen.findByTestId("folio-project");
    const path = within(openRow("proposal:p-sync")).getByTestId("folio-build-path");
    expect(path.textContent).toContain("It is merged into main by itself");
  });
});

describe("every word on the page is a word", () => {
  /** A catalog key that reached the screen unresolved, in the text or in a label, a title or a placeholder. */
  function rawKeys(): string[] {
    const found = new Set<string>();
    const scan = (text: string | null) => {
      for (const match of (text ?? "").matchAll(/\bfolio\.[a-z0-9_]+(?:\.[a-z0-9_]+)*/g)) found.add(match[0]);
    };
    scan(document.body.textContent);
    for (const element of document.body.querySelectorAll("[title], [aria-label], [placeholder]")) {
      scan(element.getAttribute("title"));
      scan(element.getAttribute("aria-label"));
      scan(element.getAttribute("placeholder"));
    }
    return [...found];
  }

  /** Opens every row in turn, unfolds what it has, and collects raw keys on the way. */
  function readEveryRow(): string[] {
    const found = new Set<string>(rawKeys());
    for (const key of rowKeys()) {
      fireEvent.click(rowOf(key!));
      const pane = screen.queryByTestId("folio-pane");
      if (!pane) continue;
      for (const raw of rawKeys()) found.add(raw);
      for (const toggle of within(pane).queryAllByTestId("folio-prompt-toggle")) fireEvent.click(toggle);
      const changes = within(pane).queryByTestId("folio-changes-open");
      if (changes) fireEvent.click(changes);
      for (const raw of rawKeys()) found.add(raw);
      const reject = within(pane).queryByTestId("folio-reject-open");
      if (reject) fireEvent.click(reject);
      for (const raw of rawKeys()) found.add(raw);
      const commitsTab = within(pane).queryByTestId("folio-local-pr-tab-commits");
      if (commitsTab) {
        fireEvent.click(commitsTab);
        for (const raw of rawKeys()) found.add(raw);
      }
      const filesTab = within(pane).queryByTestId("folio-local-pr-tab-files");
      if (filesTab) {
        fireEvent.click(filesTab);
        for (const raw of rawKeys()) found.add(raw);
      }
      fireEvent.click(within(pane).getByTestId("folio-back"));
    }
    return [...found];
  }

  it("on the working page, with every entry opened, in every project", async () => {
    vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
    renderView();
    await screen.findByTestId("folio-project");
    expect(readEveryRow()).toEqual([]);
    wholeList();
    for (const pill of screen.getAllByTestId("folio-kind")) {
      fireEvent.click(pill);
      expect(rawKeys()).toEqual([]);
    }
    fireEvent.click(screen.getByTestId("folio-scout"));
    await screen.findByTestId("folio-scout-sent");
    expect(rawKeys()).toEqual([]);

    fireEvent.click(screen.getAllByTestId("folio-tab").find((tab) => tab.dataset.project === "tide-table")!);
    const localPane = openRow("review:r-units");
    fireEvent.click(within(localPane).getByTestId("folio-local-pr-tab-files"));
    await screen.findByTestId("folio-diff");
    fireEvent.click(within(localPane).getByTestId("folio-back"));
    expect(readEveryRow()).toEqual([]);

    fireEvent.click(screen.getByTestId("folio-projects-open"));
    expect(screen.getByTestId("folio-projects")).toBeTruthy();
    expect(rawKeys()).toEqual([]);
  });

  it("on the first visit, while reading, when paused, when blocked and when empty", async () => {
    state = firstVisitOverview();
    renderView();
    await screen.findByTestId("folio-first-visit");
    expect(rawKeys()).toEqual([]);
    cleanup();

    state = readingOverview();
    renderView();
    await screen.findByTestId("folio-reading");
    expect(rawKeys()).toEqual([]);
    cleanup();

    state = { ...workingOverview(), paused: true };
    state.projects[0].blocked = "The folder has changes that are not committed.";
    state.projects[0].mode = 3;
    state.proposals = [];
    state.runs = [];
    state.checks = [];
    state.lessons = [];
    state.record = [];
    state.goals = [];
    renderView();
    await screen.findByTestId("folio-project");
    expect(screen.getByTestId("folio-proposals-empty").textContent).toContain("as soon as work can run here again");
    // Nothing to list yet: the one section says when the first proposals come, and the field stands above it.
    expect(rowKeys()).toEqual([]);
    expect(within(screen.getByTestId("folio-inbox")).getAllByRole("heading").map((h) => h.textContent)).toEqual(["Needs you"]);
    expect(screen.getByTestId("folio-idea-form")).toBeTruthy();
    expect(screen.queryByTestId("folio-kinds")).toBeNull();
    expect(rawKeys()).toEqual([]);
  });

  it("for every value the contract can send: stage, kind, source, size, outcome, journal kind", async () => {
    const stages = ["worktree", "coding", "judging", "critic", "pushing", "review", "landing", "done"] as const;
    const kinds = ["fix", "test", "feature", "prototype", "exploration", "chore"] as const;
    const sources = ["issue", "scout", "idea", "person", "signal"] as const;
    const sizes = ["small", "medium", "large"] as const;
    const template = state.runs.find((run) => run.id === "r-search")!;
    const proposal = state.proposals.find((p) => p.id === "p-mic")!;
    state.runs = [
      ...stages.map((stage, index) => ({
        ...template,
        id: `r-stage-${stage}`,
        stage,
        journal: (["stage", "nudge", "answer", "judge", "critic", "review", "note", "choice"] as const).map((kind, line) => ({
          ts_ms: template.started_ms + index * 1000 + line,
          kind,
          text: `A ${kind} line.`,
        })),
      })),
      ...(["merged", "closed", "failed", "declined", "stopped"] as const).map((runState) => ({
        ...template,
        id: `r-end-${runState}`,
        state: runState,
        stage: "done" as const,
      })),
    ];
    state.proposals = [
      ...kinds.map((kind, index) => ({
        ...proposal,
        id: `p-kind-${kind}`,
        kind,
        source: sources[index % sources.length],
        size: sizes[index % sizes.length],
      })),
      ...(["rejected", "discarded", "failed", "closed"] as const).map((dropped) => ({
        ...proposal,
        id: `p-end-${dropped}`,
        state: dropped,
        needs_seal: false,
      })),
    ];
    renderView();
    await screen.findByTestId("folio-project");
    // Five ways a run ends and four ways a proposal is dropped; a section shows six until it is asked for all.
    expect(groupKeys("past")).toHaveLength(6);
    expect(groupKeys("work")).toHaveLength(6);
    expect(rowKeys().filter((key) => key?.startsWith("work:"))).toHaveLength(stages.length);
    expect(rowKeys().filter((key) => key?.startsWith("proposal:"))).toHaveLength(kinds.length);
    expect(rowKeys().filter((key) => key?.startsWith("past:"))).toHaveLength(9);
    expect(readEveryRow()).toEqual([]);
    // Every kind of work has its pill.
    wholeList();
    expect(screen.getAllByTestId("folio-kind").map((pill) => pill.dataset.kind)).toEqual(["all", ...kinds]);
    // A line that says why a run was chosen is shown, and needs no label of its kind.
    const coding = openRow("work:r-stage-coding");
    expect(coding.textContent).toContain("A choice line.");
    expect(coding.textContent).not.toContain("choiceA choice line.");
    // No backend word is shown raw where the page has a word for it.
    const stageLines = stages.map((stage) => within(openRow(`work:r-stage-${stage}`)).getByTestId("folio-run-stage").textContent);
    for (const stage of stages) expect(stageLines).not.toContain(stage);
    expect(new Set(stageLines).size).toBe(stages.length);
  });
  // Thirty-six goals, each opened in turn: more than the default five seconds on a busy machine.
  it("for every goal, every way a run can end and every learning verdict", async () => {
    const [cell] = state.record[0].cells;
    const [goal] = state.goals;
    const spans = { recent: { clean: 2, of: 4 }, before: { clean: 2, of: 4 } };
    state.record[0].cells = (["too_few", "better", "worse", "same"] as const).map((verdict, index) => ({
      ...cell,
      level: ((index % 4) + 1) as 1 | 2 | 3 | 4,
      settled: 15,
      clean: 3,
      corrected: 3,
      closed: 3,
      failed: 3,
      declined: 3,
      nudges: 2.5,
      mastered: index === 0,
      progress: verdict === "too_few" ? { ...cell.progress, verdict, recent: null, before: null } : { ...cell.progress, verdict, ...spans },
    }));
    state.record[0].sources = (["issue", "scout", "idea", "person", "signal"] as const).map((source) => ({
      ...state.record[0].sources[0],
      source,
    }));
    // Why each end came about, as the backend says it; a miss with the cause it was examined for.
    const ends: Record<string, Partial<FolioGoal>> = {
      met_at_a_cost: { reason: { ...goal.reason, code: "guardrail_fell", guardrails: ["median_nudges"] } },
      given_up: { reason: { ...goal.reason, code: "not_this_one", text: "Not now", until_ms: goal.opened_ms + 9 * 86_400_000 } },
      superseded: { reason: { ...goal.reason, code: "level_fell", by: "g-level" } },
      missed: { cause: { code: "execution", evidence: [{ run: "r-dates", quote: "the test was never run" }], until_ms: 0 } },
    };
    state.goals = (["level", "source", "nudges"] as const).flatMap((kind) =>
      (["open", "met", "missed", "met_at_a_cost", "given_up", "superseded"] as const).flatMap((goalState) =>
        [0, 3].map((counted) => ({
          ...goal,
          id: `g-${kind}-${goalState}-${counted}`,
          kind,
          subject: kind === "source" ? "signal" : kind === "level" ? "3" : "",
          state: goalState,
          baseline: { counted, value: 1 },
          progress: { counted, value: 1.5 },
          settled_ms: goalState === "open" ? 0 : goal.opened_ms + 1000,
          ...ends[goalState],
        })),
      ),
    );
    renderView();
    await screen.findByTestId("folio-project");
    const goalKeys = rowKeys().filter((key) => key?.startsWith("goal:"));
    expect(goalKeys).toHaveLength(36);
    for (const key of goalKeys) {
      const goal = within(openRow(key!)).getByTestId("folio-goal");
      expect(goal.dataset.goal).toBe(key!.slice("goal:".length));
      expect(rawKeys()).toEqual([]);
      expect(goal.textContent).not.toMatch(/\{\w+\}/);
    }
    const cells = rowKeys().filter((key) => key?.startsWith("cell:"));
    expect(cells).toHaveLength(4);
    const states = cells.map((key) => within(rowOf(key!)).getByTestId("folio-row-icon").querySelector("[data-glyph]")?.getAttribute("data-glyph"));
    expect(states).toEqual(["mastered", "learning", "learning", "learning"]);
    for (const key of cells) {
      const detail = within(openRow(key!)).getByTestId("folio-cell");
      expect(rawKeys()).toEqual([]);
      expect(detail.textContent).not.toMatch(/\{\w+\}/);
      expect(within(detail).getByTestId("folio-cell-counts").textContent).toBe(
        "15 runs: 3 merged unchanged, 3 merged after you changed it, 3 closed or rejected, 3 failed, 3 declined by the agent",
      );
    }
    for (const source of ["issue", "scout", "idea", "person", "signal"]) {
      expect(within(openRow(`source:${source}`)).getAllByTestId("folio-rest")).toHaveLength(1);
      expect(rawKeys()).toEqual([]);
    }
    // Every placeholder was filled, in the rows too.
    wholeList();
    expect(screen.getByTestId("folio-group-learned").textContent).not.toMatch(/\{\w+\}/);
    expect(rawKeys()).toEqual([]);
  }, 30_000);
});

describe("when the page cannot be read", () => {
  it("says that Ideas & Implementation is not running when the route is missing", async () => {
    failing = { "/api/folio": [404, "Not found"] };
    renderView();
    expect((await screen.findByTestId("folio-error")).textContent).toContain("Ideas & Implementation is not running in this app yet.");
  });

  it("shows the backend's sentence and reads again on request", async () => {
    failing = { "/api/folio": [500, "The ledger is locked."] };
    renderView();
    const notice = await screen.findByTestId("folio-error");
    expect(notice.textContent).toContain("Ideas & Implementation could not be loaded (The ledger is locked.).");
    failing = {};
    fireEvent.click(within(notice).getByRole("button", { name: "Try again" }));
    await screen.findByTestId("folio-project");
  });
});

it("opens a research question with its checked evidence and competing approaches", async () => {
  state.investigations = [{
    id: "export", project: "harbor-notes", question: "Can a thread already be saved?",
    state: "closed", why: "People save conversations.", finding: "The action exists.",
    review: "", next: "", revision: "1234567890", proposal: "", options: [],
    references: [{ ref: "threads.ts:18", quote: "downloadThread()" }], unread: [], result: null,
  }];
  renderView();
  await screen.findByText("Can a thread already be saved?");
  const pane = openRow("research:export");
  expect(within(pane).getByText("The action exists.")).toBeTruthy();
  expect(within(pane).getByText("downloadThread()")).toBeTruthy();
  expect(within(pane).getByText(/threads.ts:18/)).toBeTruthy();
});
