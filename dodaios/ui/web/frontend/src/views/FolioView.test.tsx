/**
 * Folio: the first visit asks which projects to look after and shows why the
 * assistant chose the ones it did; after that a project's page shows its mode,
 * its level with the counts behind it, the proposals with the critic's
 * objection, the work in hand with its journal, and the work that waits for
 * review, on GitHub or as a diff of a local branch. Every action reaches its
 * route, and a failure is said beside the control, never in a toast.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { FolioView } from "@/views/FolioView";
import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import type { FolioOverview } from "@/lib/folioApi";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";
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
  vi.stubGlobal("fetch", backend());
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** The keys of the rows of the list, in list order. */
const rowKeys = () => screen.getAllByTestId("folio-row").map((row) => row.dataset.key);

/** Opens a row of the list and returns the reading pane. */
function openRow(key: string): HTMLElement {
  const row = screen.getAllByTestId("folio-row").find((r) => r.dataset.key === key);
  if (!row) throw new Error(`no row ${key}; rows: ${rowKeys().join(", ")}`);
  fireEvent.click(row);
  return screen.getByTestId("folio-pane");
}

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

  it("lists the work grouped by what the person does with it, and opens the first entry", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    expect(rowKeys()).toEqual([
      "review:r-paste",
      "proposal:p-mic",
      "proposal:p-sync",
      "proposal:p-export",
      "work:r-search",
      "past:run:r-dates",
      "past:run:r-cache",
      "past:proposal:p-theme",
      "goals",
      "record",
      "learned",
    ]);
    expect(within(screen.getByTestId("folio-group-needs")).getAllByTestId("folio-row")).toHaveLength(3);
    // The first entry is open: the work that waits for review.
    expect(within(screen.getByTestId("folio-pane")).getByTestId("folio-run-review").dataset.run).toBe("r-paste");
    expect(screen.getAllByTestId("folio-row")[0].getAttribute("aria-current")).toBe("true");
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
    // It moves from "Needs you" to "Up next" and stays open in the pane.
    await waitFor(() => expect(within(screen.getByTestId("folio-group-next")).getAllByTestId("folio-row").map((r) => r.dataset.key)).toContain("proposal:p-mic"));
    expect(within(screen.getByTestId("folio-pane")).getByTestId("folio-sealed")).toBeTruthy();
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
    expect(within(screen.getByTestId("folio-group-needs")).getAllByTestId("folio-row").map((r) => r.dataset.key)).toEqual([
      "review:r-paste",
      "proposal:p-sync",
    ]);
    const mic = openRow("proposal:p-mic");
    expect(within(mic).getByTestId("folio-starts-itself")).toBeTruthy();
    expect(within(mic).queryByTestId("folio-seal")).toBeNull();
    expect(within(openRow("proposal:p-sync")).getByTestId("folio-seal")).toBeTruthy();
  });

  it("adds the person's own idea and asks for new work", async () => {
    renderView();
    fireEvent.click(await screen.findByTestId("folio-idea-open"));
    // An empty form is not sent.
    fireEvent.click(screen.getByTestId("folio-idea-send"));
    expect(within(screen.getByTestId("folio-idea-form")).getByRole("alert").textContent).toContain("Write a line for the title");
    expect(writes()).toEqual([]);
    fireEvent.change(screen.getByTestId("folio-idea-title"), { target: { value: "Dark mode for the export" } });
    fireEvent.change(screen.getByTestId("folio-idea-prompt"), { target: { value: "The exported page follows the theme." } });
    fireEvent.click(screen.getByTestId("folio-idea-send"));
    await waitFor(() =>
      expect(calls).toContainEqual({
        url: "/api/folio/proposals",
        method: "POST",
        body: { project: "harbor-notes", title: "Dark mode for the export", prompt: "The exported page follows the theme." },
      }),
    );
    await waitFor(() => expect(screen.queryByTestId("folio-idea-form")).toBeNull());
    await waitFor(() => expect(rowKeys()).toContain("proposal:p-own"));

    fireEvent.click(screen.getByTestId("folio-scout"));
    expect((await screen.findByTestId("folio-scout-sent")).textContent).toContain("Nova is reading the project.");
    expect(calls).toContainEqual({ url: "/api/folio/scout", method: "POST", body: { project: "harbor-notes" } });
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

  it("stops a run and opens the agent's thread in the Agentic IDE", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const run = within(openRow("work:r-search")).getByTestId("folio-run-building");
    fireEvent.click(within(run).getByTestId("folio-open-thread"));
    expect(useEventStore.getState().activeSection).toBe("agentic-ide");
    expect(useIdeThreadsStore.getState().layout).toBe("threads");
    useEventStore.setState({ activeSection: "folio" });
    fireEvent.click(within(screen.getByTestId("folio-pane")).getByTestId("folio-stop"));
    await waitFor(() => expect(writes()).toEqual(["POST /api/folio/runs/r-search/stop"]));
    await waitFor(() => expect(rowKeys()).not.toContain("work:r-search"));
    expect(rowKeys()).toContain("past:run:r-search");
  });
});

describe("a run in review", () => {
  it("on GitHub shows the decision first, then the summary, the tests, the files, the critic and the pull request", async () => {
    renderView();
    const run = within(await screen.findByTestId("folio-pane")).getByTestId("folio-run-review");
    expect(run.dataset.host).toBe("github");
    expect(run.textContent).toContain("Pasting a picture keeps its file name");
    expect(run.textContent).toContain("A second picture no longer replaces the first.");
    expect(within(run).getByTestId("folio-tests").textContent).toBe("52 passed, 0 failed (2 new)");
    expect([...within(run).getByTestId("folio-changed").querySelectorAll("li")].map((li) => li.textContent)).toEqual([
      "src/editor/paste.ts",
      "src/editor/paste.test.ts",
      "src/files/names.ts",
    ]);
    expect(within(run).getByTestId("folio-critic").dataset.verdict).toBe("pass");
    const pr = within(run).getByTestId("folio-pr");
    expect(pr.querySelector("a")?.getAttribute("href")).toBe("https://github.com/example/harbor-notes/pull/231");
    expect(pr.textContent).toContain("Pull request #231");
    expect(within(pr).getByTestId("folio-pr-draft").textContent).toBe("open");
    const checks = within(pr).getByTestId("folio-pr-checks");
    expect(checks.textContent).toContain("Checks: passed");
    expect(checks.getAttribute("href")).toBe("https://github.com/example/harbor-notes/actions/runs/9001");
    // The approval stands before the summary.
    const text = run.textContent ?? "";
    expect(text.indexOf("Approve and merge")).toBeLessThan(text.indexOf("A second picture no longer replaces the first."));
    // A GitHub review needs no diff here.
    expect(within(run).queryByTestId("folio-diff")).toBeNull();
    expect(calls.some((c) => c.url.endsWith("/diff"))).toBe(false);
  });

  it("approves, which merges", async () => {
    renderView();
    const run = within(await screen.findByTestId("folio-pane")).getByTestId("folio-run-review");
    fireEvent.click(within(run).getByTestId("folio-approve"));
    await waitFor(() => expect(writes()).toEqual(["POST /api/folio/runs/r-paste/approve"]));
    await waitFor(() => expect(rowKeys()).toContain("past:run:r-paste"));
    const merged = within(openRow("past:run:r-paste")).getByTestId("folio-chronicle-entry");
    expect(merged.dataset.outcome).toBe("merged");
    expect(merged.textContent).toContain("Pasting a picture keeps its file name");
  });

  it("sends a request for changes as an order to the coding agent", async () => {
    renderView();
    const run = within(await screen.findByTestId("folio-pane")).getByTestId("folio-run-review");
    fireEvent.click(within(run).getByTestId("folio-changes-open"));
    fireEvent.change(within(run).getByTestId("folio-changes-text"), { target: { value: "Use the date, not a counter." } });
    fireEvent.click(within(run).getByTestId("folio-changes-send"));
    await waitFor(() =>
      expect(calls).toContainEqual({
        url: "/api/folio/runs/r-paste/changes",
        method: "POST",
        body: { text: "Use the date, not a counter." },
      }),
    );
    await waitFor(() => expect(screen.queryByTestId("folio-changes-form")).toBeNull());
  });

  it("rejects only after the person has confirmed it", async () => {
    renderView();
    const run = within(await screen.findByTestId("folio-pane")).getByTestId("folio-run-review");
    fireEvent.click(within(run).getByTestId("folio-reject-open"));
    expect(within(run).getByTestId("folio-reject-confirm").textContent).toContain(
      "The pull request is closed and its branch is deleted.",
    );
    expect(writes()).toEqual([]);
    fireEvent.click(within(run).getByTestId("folio-reject"));
    await waitFor(() => expect(writes()).toEqual(["POST /api/folio/runs/r-paste/reject"]));
  });

  it("of a project that is not on GitHub shows the diff of its local branch", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    fireEvent.click(screen.getAllByTestId("folio-tab").find((tab) => tab.dataset.project === "tide-table")!);
    const page = screen.getByTestId("folio-project");
    expect(page.dataset.project).toBe("tide-table");
    // Mode 2 on a local project stops at a branch, and its switch says so.
    expect(screen.getByTestId("folio-mode-2").getAttribute("title")).toContain("stops at a local branch");
    const run = within(screen.getByTestId("folio-pane")).getByTestId("folio-run-review");
    expect(run.dataset.host).toBe("local");
    expect(within(run).getByTestId("folio-local-note").textContent).toContain("folio/height-in-feet");
    expect(within(run).queryByTestId("folio-pr")).toBeNull();
    // The critic's objection is written out.
    expect(within(run).getByTestId("folio-critic").dataset.verdict).toBe("object");
    expect(within(run).getByTestId("folio-critic").textContent).toContain("The factor 3.28 is rounded too early.");

    const diff = await within(run).findByTestId("folio-diff");
    expect(calls.map((c) => c.url)).toContain("/api/folio/runs/r-units/diff");
    const files = within(diff).getAllByTestId("folio-diff-file");
    expect(files.map((file) => file.textContent)).toEqual(["tide/format.pychanged+6−2", "tests/test_format.pynew+9−0"]);
    expect(files[0].getAttribute("aria-pressed")).toBe("true");
    const lines = [...within(diff).getByTestId("folio-diff-code").querySelectorAll("[data-kind]")] as HTMLElement[];
    expect(lines.filter((line) => line.dataset.kind === "add")).toHaveLength(6);
    expect(lines.filter((line) => line.dataset.kind === "del")).toHaveLength(2);
    // A removed line carries its old number, an added line its new one.
    const removed = lines.find((line) => line.dataset.kind === "del")!;
    expect([...removed.querySelectorAll('[data-cell="no"]')].map((cell) => cell.textContent)).toEqual(["15", ""]);
    const added = lines.find((line) => line.dataset.kind === "add")!;
    expect([...added.querySelectorAll('[data-cell="no"]')].map((cell) => cell.textContent)).toEqual(["", "15"]);
    // The second file opens on a click.
    fireEvent.click(files[1]);
    expect(within(diff).getByTestId("folio-diff-code").textContent).toContain("def test_height_rounds_to_one_decimal():");

    expect(within(run).getByTestId("folio-approve").textContent).toBe("Approve and merge the branch");
    fireEvent.click(within(run).getByTestId("folio-reject-open"));
    expect(within(run).getByTestId("folio-reject-confirm").textContent).toContain("Reject this work? Its branch is deleted.");
  });
});

describe("the history, the checks and the lessons", () => {
  it("keeps failed attempts visible, struck through, with their note", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    // Newest first.
    expect(within(screen.getByTestId("folio-group-past")).getAllByTestId("folio-row").map((r) => r.dataset.key)).toEqual([
      "past:run:r-dates",
      "past:run:r-cache",
      "past:proposal:p-theme",
    ]);
    const merged = within(openRow("past:run:r-dates")).getByTestId("folio-chronicle-entry");
    expect(merged.dataset.outcome).toBe("merged");
    expect(merged.querySelector("s")).toBeNull();
    expect(merged.textContent).toContain("Sort notes by the day they were written");
    const failed = within(openRow("past:run:r-cache")).getByTestId("folio-chronicle-entry");
    expect(failed.querySelector("s")?.textContent).toBe("Cache the rendered preview");
    expect(failed.textContent).toContain("The hypothesis did not hold, so nothing was merged.");
    expect(failed.textContent).toContain("failed");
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
    expect(within(screen.getByTestId("folio-group-past")).getAllByTestId("folio-row").map((r) => r.dataset.key)).toEqual([
      "past:run:r-notes",
      "past:run:r-dates",
      "past:run:r-cache",
      "past:proposal:p-theme",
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
    const section = within(openRow("learned")).getByTestId("folio-checks");
    const checks = within(section).getAllByTestId("folio-check");
    expect(checks).toHaveLength(2);
    expect(checks[0].textContent).toContain("The tests were run, not only written");
    expect(checks[0].textContent).toContain("npm test -- --run");
    expect(checks[0].textContent).toContain("applies: every run that changes a file under src/");
    expect(within(checks[0]).getByTestId("folio-check-tally").textContent).toBe("passed 6, failed 1");
    expect(checks[1].dataset.state).toBe("archived");
    expect(within(section).getAllByTestId("folio-lesson")).toHaveLength(2);
  });
});

describe("the goals it set itself and what it knows about its work", () => {
  it("lists them under what it learned, with the counts in the row", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const learned = within(screen.getByTestId("folio-group-learned")).getAllByTestId("folio-row");
    expect(learned.map((row) => row.dataset.key)).toEqual(["goals", "record", "learned"]);
    expect(learned[0].textContent).toContain("Goals Nova set itself");
    expect(learned[0].textContent).toContain("2 open, 2 judged");
    expect(learned[1].textContent).toContain("What it knows about its work");
    expect(learned[1].textContent).toContain("9 finished runs counted");
  });

  it("shows each goal as a sentence with its baseline, its progress in counts and its result", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const section = within(openRow("goals")).getByTestId("folio-goals");
    expect(within(section).getByRole("heading", { name: "Goals Nova set itself" })).toBeTruthy();
    const goals = within(section).getAllByTestId("folio-goal");
    // The open goals first, then the settled ones, the newest first.
    expect(goals.map((goal) => `${goal.dataset.goal}:${goal.dataset.state}`)).toEqual([
      "g-source:open",
      "g-level:open",
      "g-nudges:met",
      "g-first:missed",
    ]);
    const [source, level, nudges, first] = goals;
    expect(level.textContent).toContain("Reach level 3");
    expect(level.textContent).toContain("At least 3 of the next 5 level-2 runs are merged unchanged.");
    expect(within(level).getByTestId("folio-goal-progress").textContent).toBe("2 of 5 runs so far, 1 of them merged unchanged.");
    expect(within(level).getByTestId("folio-goal-baseline").textContent).toBe(
      "When it was set: 2 of the last 5 level-2 runs merged unchanged.",
    );
    expect(within(level).getByTestId("folio-goal-state").textContent).toBe("open");

    expect(source.textContent).toContain("Propose better work");
    expect(source.textContent).toContain("At most 1 of the next 4 proposals from this source (an idea of Nova) are declined or discarded.");
    expect(within(source).getByTestId("folio-goal-progress").textContent).toBe("1 of 4 proposals so far, 1 of them declined or discarded.");
    expect(within(source).getByTestId("folio-goal-baseline").textContent).toBe(
      "When it was set: 3 of its last 4 proposals declined or discarded.",
    );

    // A settled goal stays, with the numbers it was judged by.
    expect(nudges.textContent).toContain("Need fewer follow-up orders");
    expect(within(nudges).getByTestId("folio-goal-state").textContent).toBe("met");
    expect(within(nudges).getByTestId("folio-goal-progress").textContent).toBe("The median over 5 runs was 1.");
    expect(within(nudges).getByTestId("folio-goal-baseline").textContent).toBe("When it was set: a median of 3 over the last 5 runs.");
    expect(within(first).getByTestId("folio-goal-state").textContent).toBe("missed");
    expect(within(first).getByTestId("folio-goal-progress").textContent).toBe("2 of 5 runs were merged unchanged.");
    expect(within(first).getByTestId("folio-goal-baseline").textContent).toBe("When it was set, no such run had finished here.");
    expect(section.textContent).not.toContain("%");
  });

  it("says a median over no run only as how many runs are in", async () => {
    const open = state.goals.find((goal) => goal.id === "g-nudges")!;
    Object.assign(open, { state: "open", settled_ms: 0, progress: { counted: 0, value: 0 } });
    renderView();
    await screen.findByTestId("folio-project");
    const pane = openRow("goals");
    const goal = within(pane).getAllByTestId("folio-goal").find((entry) => entry.dataset.goal === "g-nudges")!;
    expect(within(goal).getByTestId("folio-goal-progress").textContent).toBe("0 of 5 runs so far.");
    open.progress = { counted: 2, value: 1.5 };
    await client.invalidateQueries({ queryKey: folioKeys.all });
    await waitFor(() => {
      const again = within(screen.getByTestId("folio-pane")).getAllByTestId("folio-goal").find((entry) => entry.dataset.goal === "g-nudges")!;
      expect(within(again).getByTestId("folio-goal-progress").textContent).toBe("2 of 5 runs so far, with a median of 1.5.");
    });
  });

  it("counts how the runs of each kind of work ended, and says the learning progress in counts", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const section = within(openRow("record")).getByTestId("folio-record");
    expect(within(section).getByRole("heading", { name: "What it knows about its work" })).toBeTruthy();
    // The record is a map: a square per kind of work and level, two of them with runs.
    const squares = within(section).getAllByTestId("folio-map-cell");
    expect(squares).toHaveLength(24);
    const filled = squares.filter((square) => square.dataset.state !== "unknown");
    expect(filled.map((square) => `${square.dataset.kind}:${square.dataset.level}:${square.dataset.state}`)).toEqual([
      "fix:1:learning",
      "prototype:3:too_few",
    ]);
    // The first square with a run is selected, and says its counts in sentences.
    const first = within(section).getByTestId("folio-cell");
    expect(first.textContent).toContain("Fix");
    expect(first.textContent).toContain("level 1 work");
    expect(first.textContent).toContain("found while reading the code");
    expect(within(first).getByTestId("folio-cell-counts").textContent).toBe(
      "8 runs: 5 merged unchanged, 2 merged after you changed it, 1 declined by the agent",
    );
    expect(within(first).getByTestId("folio-cell-progress").textContent).toBe(
      "Getting better: 3 of the last 4 runs merged unchanged, 2 of the 4 before.",
    );
    expect(first.textContent).toContain("follow-up orders per run, median: 1");
    expect(within(first).getByTestId("folio-cell-state").textContent).toBe("Learning");
    // With too few runs the page says so, with the number of runs, and claims nothing.
    expect(within(filled[1]).getByTestId("folio-map-state").textContent).toBe("Too few: 1 of 8");
    fireEvent.click(filled[1]);
    const second = within(section).getByTestId("folio-cell");
    expect(within(second).getByTestId("folio-cell-counts").textContent).toBe("1 run: 1 failed");
    const few = within(second).getByTestId("folio-cell-progress");
    expect(few.dataset.verdict).toBe("too_few");
    expect(few.textContent).toBe("Too few runs to say whether it is getting better: 1 of the 8 needed.");
    expect(section.textContent).not.toContain("%");
  });

  it("a mark on the map opens its run in the reading pane", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const section = within(openRow("record")).getByTestId("folio-record");
    const marks = within(section).getAllByTestId("folio-map-mark");
    // Five marks for the fix square, one for the prototype; the page holds two of those runs.
    expect(marks).toHaveLength(6);
    expect(marks.filter((mark) => mark.tagName === "BUTTON").map((mark) => mark.dataset.run)).toEqual(["r-dates", "r-cache"]);
    fireEvent.click(marks.find((mark) => mark.dataset.run === "r-cache")!);
    const entry = within(screen.getByTestId("folio-pane")).getByTestId("folio-chronicle-entry");
    expect(entry.dataset.outcome).toBe("failed");
    expect(entry.textContent).toContain("Cache the rendered preview");
    expect(screen.getAllByTestId("folio-row").find((row) => row.dataset.key === "past:run:r-cache")!.getAttribute("aria-current")).toBe("true");
    // The same run by name, below the map.
    const lines = within(openRow("record")).getAllByTestId("folio-cell-run");
    fireEvent.click(within(lines[0]).getByRole("button", { name: /Sort notes by the day they were written/ }));
    expect(within(screen.getByTestId("folio-pane")).getByTestId("folio-chronicle-entry").dataset.outcome).toBe("merged");
  });

  it("says that a source rests, since when and why, with the counts", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const section = within(openRow("record")).getByTestId("folio-record");
    const sources = within(section).getAllByTestId("folio-source");
    expect(sources.map((source) => `${source.dataset.source}:${source.dataset.rested}`)).toEqual(["idea:true", "scout:false"]);
    const counts = within(sources[0]).getByTestId("folio-source-counts").textContent;
    for (const part of ["started: 1", "declined by the agent: 0", "discarded by you: 3", "merged: 0"]) {
      expect(counts).toContain(part);
    }
    const rest = within(sources[0]).getByTestId("folio-rest");
    expect(rest.getAttribute("role")).toBe("status");
    expect(rest.textContent).toContain("Resting since ");
    expect(rest.textContent).toContain("its last 3 proposals were declined or discarded (declined: 0, discarded: 3)");
    expect(rest.textContent).toContain("Nova starts none of its proposals by itself. You can still approve them.");
    expect(within(sources[1]).queryByTestId("folio-rest")).toBeNull();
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
    const record = openRow("record");
    const square = within(record).getAllByTestId("folio-map-cell")[0];
    expect(square.dataset.state).toBe("mastered");
    expect(within(square).getByTestId("folio-map-state").textContent).toBe("Mastered");
    const said = within(within(record).getByTestId("folio-cell")).getByTestId("folio-cell-state");
    expect(said.textContent).toBe("Mastered");
    expect(said.getAttribute("title")).toContain("Nova starts other kinds of work first.");
  });

  it("a project without a settled run says that there is nothing to count yet", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    fireEvent.click(screen.getAllByTestId("folio-tab").find((tab) => tab.dataset.project === "tide-table")!);
    expect(within(openRow("goals")).getByTestId("folio-goals-empty").textContent).toContain("No goal yet.");
    const record = openRow("record");
    expect(within(record).getByTestId("folio-record-empty").textContent).toContain("No run has come to an end here yet");
    expect(within(record).getByTestId("folio-sources-empty")).toBeTruthy();
    // The map is there all the same, every square still unknown.
    const squares = within(record).getAllByTestId("folio-map-cell");
    expect(squares).toHaveLength(24);
    expect(new Set(squares.map((square) => square.dataset.state))).toEqual(new Set(["unknown"]));
  });
});

describe("the pictures that explain the work", () => {
  it("shows who built a run and its pull request, in the row and in the pane", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const row = screen.getAllByTestId("folio-row").find((r) => r.dataset.key === "review:r-paste")!;
    expect(within(row).getByTestId("folio-agent").textContent).toBe("pilot");
    expect(within(row).getByTestId("folio-pr-badge").textContent).toContain("#231");
    const pane = openRow("review:r-paste");
    expect(within(pane).getByTestId("folio-pr-badge").dataset.state).toBe("open");
    expect(within(pane).getByTestId("folio-agent").textContent).toBe("pilot");
    // A merged run in the history shows its pull request as merged.
    const merged = openRow("past:run:r-dates");
    expect(within(merged).getByTestId("folio-pr-badge").dataset.state).toBe("merged");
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
      const pane = openRow(key!);
      for (const toggle of within(pane).queryAllByTestId("folio-prompt-toggle")) fireEvent.click(toggle);
      const changes = within(pane).queryByTestId("folio-changes-open");
      if (changes) fireEvent.click(changes);
      for (const raw of rawKeys()) found.add(raw);
      const reject = within(pane).queryByTestId("folio-reject-open");
      if (reject) fireEvent.click(reject);
      for (const raw of rawKeys()) found.add(raw);
    }
    return [...found];
  }

  it("on the working page, with every entry opened, in every project", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    expect(readEveryRow()).toEqual([]);
    fireEvent.click(screen.getByTestId("folio-idea-open"));
    fireEvent.click(screen.getByTestId("folio-idea-send"));
    expect(rawKeys()).toEqual([]);
    expect(rawKeys()).toEqual([]);

    fireEvent.click(screen.getAllByTestId("folio-tab").find((tab) => tab.dataset.project === "tide-table")!);
    await screen.findByTestId("folio-diff");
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
    // The only entries are what was learned, and each says what will appear there.
    expect(rowKeys()).toEqual(["goals", "record", "learned"]);
    expect(within(openRow("goals")).getByTestId("folio-goals-empty")).toBeTruthy();
    expect(rawKeys()).toEqual([]);
    expect(within(openRow("record")).getByTestId("folio-record-empty")).toBeTruthy();
    expect(rawKeys()).toEqual([]);
    openRow("learned");
    expect(screen.getByTestId("folio-checks-empty")).toBeTruthy();
    expect(screen.getByTestId("folio-lessons-empty")).toBeTruthy();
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
    expect(rowKeys().filter((key) => key?.startsWith("work:"))).toHaveLength(stages.length);
    expect(rowKeys().filter((key) => key?.startsWith("proposal:"))).toHaveLength(kinds.length);
    // Five ways a run ends and four ways a proposal is dropped; the first eight are shown.
    expect(rowKeys().filter((key) => key?.startsWith("past:"))).toHaveLength(8);
    fireEvent.click(screen.getByTestId("folio-past-more"));
    expect(rowKeys().filter((key) => key?.startsWith("past:"))).toHaveLength(9);
    expect(readEveryRow()).toEqual([]);
    // A line that says why a run was chosen is shown, and needs no label of its kind.
    const coding = openRow("work:r-stage-coding");
    expect(coding.textContent).toContain("A choice line.");
    expect(coding.textContent).not.toContain("choiceA choice line.");
    // No backend word is shown raw where the page has a word for it.
    const stageLines = stages.map((stage) => within(openRow(`work:r-stage-${stage}`)).getByTestId("folio-run-stage").textContent);
    for (const stage of stages) expect(stageLines).not.toContain(stage);
    expect(new Set(stageLines).size).toBe(stages.length);
  });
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
    state.goals = (["level", "source", "nudges"] as const).flatMap((kind) =>
      (["open", "met", "missed"] as const).flatMap((goalState) =>
        [0, 3].map((counted) => ({
          ...goal,
          id: `g-${kind}-${goalState}-${counted}`,
          kind,
          subject: kind === "source" ? "signal" : kind === "level" ? "3" : "",
          state: goalState,
          baseline: { counted, value: 1 },
          progress: { counted, value: 1.5 },
          settled_ms: goalState === "open" ? 0 : goal.opened_ms + 1000,
        })),
      ),
    );
    renderView();
    await screen.findByTestId("folio-project");
    const goals = openRow("goals");
    expect(within(goals).getAllByTestId("folio-goal")).toHaveLength(18);
    expect(rawKeys()).toEqual([]);
    expect(within(goals).getByTestId("folio-goals").textContent).not.toMatch(/\{\w+\}/);
    const record = openRow("record");
    const squares = within(record).getAllByTestId("folio-map-cell").filter((square) => square.dataset.state !== "unknown");
    expect(squares.map((square) => square.dataset.state)).toEqual(["mastered", "learning", "learning", "learning"]);
    for (const square of squares) {
      fireEvent.click(square);
      expect(rawKeys()).toEqual([]);
    }
    fireEvent.click(squares[0]);
    expect(within(record).getAllByTestId("folio-rest")).toHaveLength(5);
    expect(within(record).getAllByTestId("folio-cell-counts")[0].textContent).toBe(
      "15 runs: 3 merged unchanged, 3 merged after you changed it, 3 closed or rejected, 3 failed, 3 declined by the agent",
    );
    expect(rawKeys()).toEqual([]);
    // Every placeholder was filled, in the rows too.
    expect(within(record).getByTestId("folio-record").textContent).not.toMatch(/\{\w+\}/);
    expect(screen.getByTestId("folio-group-learned").textContent).not.toMatch(/\{\w+\}/);
  });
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
