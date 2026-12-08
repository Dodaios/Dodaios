/**
 * Was it worth it? The weekly question is an ordinary row of "Needs you": an
 * icon, the question on one line, and one quiet line of facts that ends with
 * when it was asked. Its detail opens over the list with the two answers right
 * under the title and a field for a sentence, which reaches the backend word
 * for word. The person switches the question off there and on again where the
 * answers are counted; the counts stand beside "met" in a goal's detail and
 * beside the outcomes in a kind of work's, in counts, with too few said so.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { FolioView } from "@/views/FolioView";
import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import { normalizeOverview, type FolioOverview } from "@/lib/folioApi";
import { useEventStore } from "@/store/events";
import { worthOverview } from "./testFixtures";

type Call = { url: string; method: string; body: Record<string, unknown> | undefined };

let state: FolioOverview;
let calls: Call[];
let failing: [number, string] | null;

/** The backend as the question needs it: the page, and `POST /worth` moving its state as the real one does. */
function backend() {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const body = typeof init?.body === "string" ? (JSON.parse(init.body) as Record<string, unknown>) : undefined;
    calls.push({ url, method, body });
    const json = (payload: unknown, status = 200) => new Response(JSON.stringify(payload), { status });
    if (url === "/api/folio") return json(state);
    if (url === "/api/folio/worth" && method === "POST") {
      if (failing) return json({ detail: failing[1] }, failing[0]);
      const worth = state.worth!;
      if (typeof body?.asking === "boolean") {
        worth.asking = body.asking;
        if (!body.asking) worth.question = null;
      } else {
        worth.question = null;
      }
      return json(worth);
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

const writes = () => calls.filter((call) => call.method !== "GET");

/** Opens a row of the list by its key and returns the detail over the list. */
async function openRow(key: string): Promise<HTMLElement> {
  await screen.findByTestId("folio-inbox");
  for (const more of screen.queryAllByTestId("folio-view-all")) {
    if (more.getAttribute("aria-expanded") !== "true") fireEvent.click(more);
  }
  const row = screen.getAllByTestId("folio-row").find((found) => found.dataset.key === key);
  if (!row) throw new Error(`no row ${key}`);
  fireEvent.click(row);
  return screen.getByTestId("folio-pane");
}

beforeAll(async () => {
  setUiLanguage("en");
  await loadLocaleChunk("folio");
});

beforeEach(() => {
  state = worthOverview();
  calls = [];
  failing = null;
  useEventStore.setState({ activeSection: "folio", toasts: [], assistantName: "Nova" });
  vi.stubGlobal("fetch", backend());
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("the weekly question about worth", () => {
  it("is an ordinary row of Needs you: an icon, the question, and facts that end with when it was asked", async () => {
    renderView();
    const needs = await screen.findByTestId("folio-group-needs");
    const row = within(needs)
      .getAllByTestId("folio-row")
      .find((found) => found.dataset.type === "worth")!;
    expect(row.dataset.key).toBe("worth:run-r-dates");
    expect(within(row).getByTestId("folio-row-title").textContent).toBe("A question for you: Was “Sort notes by the day they were written” worth it?");
    expect(within(row).getByTestId("folio-row-facts").textContent).toBe("Fix · Merged");
    expect(within(row).getByTestId("folio-row-when").textContent).toMatch(/^ · asked .*3 hours ago$/);
    // A row holds no button, no badge and nothing at its right.
    expect(within(row).queryByRole("button")).toBeNull();
  });

  it("is not on the page when the backend sends none, and never in another project's list", async () => {
    state.worth = { asking: true, question: null, rest_days: 28 };
    renderView();
    await screen.findByTestId("folio-inbox");
    expect(screen.queryAllByTestId("folio-row").filter((row) => row.dataset.type === "worth")).toEqual([]);
    cleanup();
    state = worthOverview();
    state.worth!.question!.project = "tide-table";
    renderView();
    await screen.findByTestId("folio-inbox");
    expect(screen.queryAllByTestId("folio-row").filter((row) => row.dataset.type === "worth")).toEqual([]);
  });

  it("answers with one tap and sends the sentence word for word", async () => {
    renderView();
    const pane = await openRow("worth:run-r-dates");
    const detail = within(pane).getByTestId("folio-worth");
    expect(within(detail).getByRole("heading", { level: 2 }).textContent).toBe("Was “Sort notes by the day they were written” worth it?");
    expect(within(detail).getByTestId("folio-worth-about").textContent).toMatch(/^Fix · Merged · merged /);
    expect(within(detail).getByTestId("folio-worth-rule").textContent).toBe(
      "Two “not worth it” in a row on one kind of goal, and Nova sets no goal of that kind for 28 days.",
    );
    expect(within(detail).getByTestId("folio-worth-until").textContent).toMatch(/^Left alone, the question disappears on .+: that counts as no answer, not as “no”\.$/);
    const note = within(detail).getByTestId("folio-worth-note") as HTMLTextAreaElement;
    expect(note.maxLength).toBe(1000);
    const said = "  Saved me an hour,\n but the dates were wrong first.  ";
    fireEvent.change(note, { target: { value: said } });
    fireEvent.click(within(detail).getByTestId("folio-worth-no"));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toEqual({
      url: "/api/folio/worth",
      method: "POST",
      body: { question: "run-r-dates", answer: "not_worth", note: said },
    });
    // Answered: the row leaves the list and the detail gives way to it.
    await waitFor(() => expect(screen.queryByTestId("folio-worth")).toBeNull());
    expect(screen.queryAllByTestId("folio-row").filter((row) => row.dataset.type === "worth")).toEqual([]);
  });

  it("says a refused answer beside its buttons, never in a toast", async () => {
    failing = [409, "this question is not open any more"];
    renderView();
    const pane = await openRow("worth:run-r-dates");
    fireEvent.click(within(pane).getByTestId("folio-worth-yes"));
    expect((await within(pane).findByRole("alert")).textContent).toBe("this question is not open any more");
    expect(writes()[0].body).toEqual({ question: "run-r-dates", answer: "worth", note: "" });
    expect(useEventStore.getState().toasts).toEqual([]);
  });

  it("is switched off in its detail and on again where the answers are counted", async () => {
    renderView();
    const pane = await openRow("worth:run-r-dates");
    fireEvent.click(within(pane).getByTestId("folio-worth-stop"));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ asking: false });
    await waitFor(() => expect(screen.queryByTestId("folio-worth")).toBeNull());
    const goal = await openRow("goal:g-level");
    expect(within(goal).getByTestId("folio-worth-off").textContent).toContain("You switched off the weekly question about worth.");
    fireEvent.click(within(goal).getByTestId("folio-worth-on"));
    await waitFor(() => expect(writes()).toHaveLength(2));
    expect(writes()[1].body).toEqual({ asking: true });
    await waitFor(() => expect(within(screen.getByTestId("folio-pane")).queryByTestId("folio-worth-off")).toBeNull());
  });
});

describe("the answers, counted", () => {
  it("stand beside how a goal ended, with too few said as such, and a resting kind says until when", async () => {
    renderView();
    const met = await openRow("goal:g-nudges");
    expect(within(met).getByTestId("folio-goal-state").textContent).toBe("Met· worth it: 0 of 2 answers, too few to say");
    expect(within(met).getByTestId("folio-worth-rest").textContent).toMatch(/^Not worth it twice in a row: Nova sets no goal of this kind until .+\.$/);
    fireEvent.click(screen.getByTestId("folio-back"));
    const level = await openRow("goal:g-level");
    expect(within(level).getByTestId("folio-goal-worth").textContent).toBe("· worth it: 1 of 1 answers, too few to say");
    expect(within(level).queryByTestId("folio-worth-rest")).toBeNull();
    fireEvent.click(screen.getByTestId("folio-back"));
    const source = await openRow("goal:g-source");
    expect(within(source).queryByTestId("folio-goal-worth")).toBeNull();
  });

  it("stand beside the outcomes of a kind of work, as a count once there are enough", async () => {
    renderView();
    const cell = await openRow("cell:scout:fix:1");
    expect(within(cell).getByTestId("folio-cell-worth").textContent).toBe(" · worth it: 3 of 4 answers");
    fireEvent.click(screen.getByTestId("folio-back"));
    const other = await openRow("cell:scout:prototype:3");
    expect(within(other).queryByTestId("folio-cell-worth")).toBeNull();
    expect(within(other).queryByTestId("folio-worth-note-line")).toBeNull();
  });
});

describe("the contract", () => {
  it("reads the question and the counts, with the question on and nothing asked when the backend says nothing", () => {
    const empty = normalizeOverview({ record: [{ project: "k" }] });
    expect(empty.worth).toEqual({ asking: true, question: null, rest_days: 0 });
    expect(empty.record[0].worth).toEqual({ goals: [], cells: [] });
    const read = normalizeOverview({
      worth: { asking: false, rest_days: 28, question: { id: "goal-g1", project: "k", about: "goal", ref: "g1", facts: { kind: "level", subject: "2" } } },
      record: [{ project: "k", worth: { goals: [{ kind: "level", worth: 2, not_worth: 1, answered: 3, too_few: false, needed: 3, rest_until_ms: 5 }] } }],
    });
    expect(read.worth?.asking).toBe(false);
    expect(read.worth?.question?.about).toBe("goal");
    expect(read.worth?.question?.facts.subject).toBe("2");
    expect(read.record[0].worth.goals[0]).toEqual({ kind: "level", worth: 2, not_worth: 1, answered: 3, too_few: false, needed: 3, rest_until_ms: 5 });
  });
});
