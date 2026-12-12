/**
 * Goals the assistant composed from the goal grammar: one that waits for the
 * person stands under "Needs you" and opens with "Set this goal" and "Not this
 * one"; a refusal is said in words beside the control, never in a toast; one
 * that is open reads like any other goal, marked as composed, in counts.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { FolioView } from "@/views/FolioView";
import { loadLocaleChunk, setUiLanguage, translate as t } from "@/i18n";
import { composedSentence, normalizeOverview, type FolioGoal, type FolioOverview } from "@/lib/folioApi";
import { useEventStore } from "@/store/events";
import { aboutWords, composedLine, composedText, composedTitle } from "./ComposedGoal";
import { workingOverview } from "./testFixtures";
import { inbox, projectPage, waitingFor } from "./words";

const DAY = 86_400_000;

let state: FolioOverview;
let calls: string[];
/** The reason code the seal route answers with; "" when it sets the goal. */
let refuse: string;

function composedGoal(now: number): FolioGoal {
  return {
    id: "g-composed",
    project: "harbor-notes",
    kind: "composed",
    subject: "cell:scout/fix/1",
    metric: "clean_runs",
    direction: "at_least",
    target: 4,
    span: 5,
    unit: "runs",
    baseline: { counted: 5, value: 2 },
    state: "open",
    progress: { counted: 3, value: 1 },
    opened_ms: now - 2 * DAY,
    settled_ms: 0,
    trigger: { kind: "composed", runs: [], proposals: [] },
    prediction: null,
    guardrails: [
      { metric: "median_nudges", baseline: { counted: 5, value: 1 }, reading: { counted: 3, value: 1 }, fell: false, too_few: false },
      { metric: "corrected_runs", baseline: { counted: 5, value: 0 }, reading: { counted: 3, value: 0 }, fell: false, too_few: false },
    ],
    parents: [],
    reason: { code: "", guardrails: [], by: "" },
  };
}

/** The working page, with one composed goal open and one that waits for the person. */
function overview(now = Date.now()): FolioOverview {
  const data = workingOverview(now);
  return {
    ...data,
    goals: [...data.goals, composedGoal(now)],
    waiting_goals: [
      {
        id: "w-1",
        project: "harbor-notes",
        sentence: {
          subject: "project",
          of: "",
          metric: "failing_check_runs",
          direction: "at_most",
          target: 1,
          span: 5,
          guardrails: [],
        },
        at_ms: now - 3 * 60_000,
      },
    ],
  };
}

function backend() {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    if (method !== "GET") calls.push(`${method} ${url}`);
    const json = (payload: unknown, status = 200) => new Response(JSON.stringify(payload), { status });
    if (url === "/api/folio") return json(state);
    const waiting = /^\/api\/folio\/projects\/([^/]+)\/goals\/waiting\/([^/]+)\/(seal|discard)$/.exec(url);
    if (waiting) {
      if (waiting[3] === "seal" && refuse) return json({ detail: refuse }, 409);
      state.waiting_goals = (state.waiting_goals ?? []).filter((item) => item.id !== waiting[2]);
      return json({ ok: true });
    }
    return json({ detail: "Not found" }, 404);
  });
}

function renderView() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <FolioView />
    </QueryClientProvider>,
  );
}

/** Opens a row of the list by its key and returns the pane over it. */
function openRow(key: string): HTMLElement {
  for (const more of screen.queryAllByTestId("folio-view-all")) {
    if (more.getAttribute("aria-expanded") !== "true") fireEvent.click(more);
  }
  const row = screen.getAllByTestId("folio-row").find((r) => r.dataset.key === key);
  if (!row) throw new Error(`no row ${key}`);
  fireEvent.click(row);
  return screen.getByTestId("folio-pane");
}

const groupKeys = (id: string) => within(screen.getByTestId(`folio-group-${id}`)).getAllByTestId("folio-row").map((row) => row.dataset.key);

beforeAll(async () => {
  setUiLanguage("en");
  await loadLocaleChunk("folio");
});

beforeEach(() => {
  state = overview();
  calls = [];
  refuse = "";
  useEventStore.setState({ activeSection: "folio", toasts: [], assistantName: "Nova" });
  vi.stubGlobal("fetch", backend());
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("a goal sentence in words", () => {
  it("names what it counts and about what, for every subject of the grammar", () => {
    expect(aboutWords(t, { subject: "project", of: "" })).toBe("the whole project");
    expect(aboutWords(t, { subject: "project", of: "2" })).toBe("level-2 work");
    expect(aboutWords(t, { subject: "cell", of: "scout/fix/1" })).toBe("Fix at level 1, found while reading the code");
    expect(aboutWords(t, { subject: "source", of: "issue" })).toBe("from an open issue");
    expect(aboutWords(t, { subject: "folder", of: "src/app/" })).toBe("changes under src/app/");
    const goal = composedGoal(Date.now());
    const said = composedSentence(goal);
    expect(said).toEqual({
      subject: "cell",
      of: "scout/fix/1",
      metric: "clean_runs",
      direction: "at_least",
      target: 4,
      span: 5,
      guardrails: ["median_nudges", "corrected_runs"],
    });
    expect(composedTitle(t, said, "en")).toBe("Runs merged unchanged: Fix at level 1, found while reading the code");
    expect(composedText(t, said)).toBe("Runs merged unchanged: at least 4 of the next 5.");
    expect(composedText(t, { ...said, metric: "median_settle_hours", direction: "at_most", target: 6 })).toBe(
      "Hours until a run ends (median): a median of at most 6 over the next 5 runs.",
    );
    // Counts, "x of n", and a median with one decimal at most.
    expect(composedLine(t, goal, "en")).toBe("So far 1 of 3; 5 are counted in all.");
    expect(composedLine(t, { ...goal, progress: { counted: 0, value: 0 } }, "en")).toBe("Nothing is counted yet.");
    expect(composedLine(t, { ...goal, state: "missed", progress: { counted: 5, value: 2 } }, "en")).toBe("Runs merged unchanged: 2 of 5.");
    const median = { ...goal, metric: "median_nudges", direction: "at_most" as const, progress: { counted: 4, value: 1.5 } };
    expect(composedLine(t, median, "en")).toBe("4 of 5 runs so far, with a median of 1.5.");
  });

  it("reads the waiting goals and the composed goals the backend sends, and counts what waits", () => {
    const data = normalizeOverview(JSON.parse(JSON.stringify(overview())));
    expect(data.goals.map((goal) => goal.kind)).toContain("composed");
    expect(data.waiting_goals?.map((item) => item.id)).toEqual(["w-1"]);
    // A waiting goal without a sentence is no goal to set.
    expect(normalizeOverview({ waiting_goals: [{ id: "x", project: "p", sentence: {} }] }).waiting_goals).toEqual([]);
    const plain = workingOverview();
    expect(waitingFor(data, "harbor-notes")).toBe(waitingFor(plain, "harbor-notes") + 1);
    const page = projectPage(data, data.projects[0]);
    const needs = inbox(page).groups.find((group) => group.id === "needs")!;
    expect(needs.items.map((item) => item.key)).toContain("waiting_goal:w-1");
  });
});

describe("a goal it composed", () => {
  it("waits under Needs you until the person sets it, and then counts", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    expect(groupKeys("needs")).toContain("waiting_goal:w-1");
    const row = screen.getAllByTestId("folio-row").find((r) => r.dataset.key === "waiting_goal:w-1")!;
    expect(within(row).getByTestId("folio-row-title").textContent).toBe(
      "waits for you to set it: Runs with checks failing on the pull request: the whole project",
    );
    expect(within(row).getByTestId("folio-row-facts").textContent).toBe("composed by Nova · waits for you to set it");
    const pane = openRow("waiting_goal:w-1");
    expect(within(pane).getByTestId("folio-goal-text").textContent).toBe("Runs with checks failing on the pull request: at most 1 of the next 5.");
    expect(within(pane).getByTestId("folio-goal-why").textContent).toContain("Nova composed this goal itself");
    fireEvent.click(within(pane).getByTestId("folio-goal-seal"));
    await waitFor(() => expect(calls).toEqual(["POST /api/folio/projects/harbor-notes/goals/waiting/w-1/seal"]));
  });

  it("says a refusal in words beside the control, never in a toast", async () => {
    refuse = "already_met";
    renderView();
    await screen.findByTestId("folio-project");
    const pane = openRow("waiting_goal:w-1");
    fireEvent.click(within(pane).getByTestId("folio-goal-seal"));
    expect((await within(pane).findByRole("alert")).textContent).toBe("The record already meets it.");
    expect(useEventStore.getState().toasts).toEqual([]);
  });

  it("lets the person say not this one", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    fireEvent.click(within(openRow("waiting_goal:w-1")).getByTestId("folio-goal-discard"));
    await waitFor(() => expect(calls).toEqual(["POST /api/folio/projects/harbor-notes/goals/waiting/w-1/discard"]));
  });

  it("reads, once open, like any other goal: marked composed, in counts, with its guardrails", async () => {
    renderView();
    await screen.findByTestId("folio-project");
    const row = screen.getAllByTestId("folio-row").find((r) => r.dataset.key === "goal:g-composed");
    expect(row).toBeTruthy();
    expect(within(row!).getByTestId("folio-row-facts").textContent).toBe("composed by Nova · 3 of 5 runs");
    const pane = openRow("goal:g-composed");
    expect(within(pane).getByTestId("folio-goal-text").textContent).toBe("Runs merged unchanged: at least 4 of the next 5.");
    expect(within(pane).getByTestId("folio-goal-progress").textContent).toBe("So far 1 of 3; 5 are counted in all.");
    expect(within(pane).getByTestId("folio-goal-baseline").textContent).toBe("When it was set: 2 of the last 5.");
    expect(within(pane).getByTestId("folio-goal-guards").textContent).toBe(
      "Must not get worse meanwhile: Follow-up orders per run (median) and Runs merged after your changes.",
    );
    expect(pane.textContent).not.toMatch(/[%{}]/);
  });
});
