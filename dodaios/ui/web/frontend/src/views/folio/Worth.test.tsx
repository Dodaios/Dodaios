/**
 * Was it worth it? The weekly question is an ordinary row of "Needs you": an
 * icon, the question on one line, and one quiet line of facts that ends with
 * when it was asked. Its detail opens over the list with the two answers right
 * under the title and a field for a sentence, which reaches the backend word
 * for word. The person switches the question off there and on again where the
 * answers are counted; the counts stand beside "met" in a goal's detail and
 * beside the outcomes in a kind of work's, in counts, with too few said so.
 */
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { FolioView } from "@/views/FolioView";
import { loadLocaleChunk, setUiLanguage, translate, type UiLanguage } from "@/i18n";
import { normalizeOverview, type FolioOverview } from "@/lib/folioApi";
import type { FolioWorthQuestion } from "@/lib/folioWorth";
import { useEventStore } from "@/store/events";
import { worthOverview } from "./testFixtures";
import { worthCount } from "./Worth";

type Call = { url: string; method: string; body: Record<string, unknown> | undefined };

let state: FolioOverview;
let calls: Call[];
/** The status and the `detail` the backend answers every `POST /worth` with while set. */
let failing: [number, unknown] | null;
/** While set, every `POST /worth` waits for it before it answers: an action still on its way. */
let hold: Promise<void> | null;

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
      if (hold) await hold;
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

/** Every language the page ships a catalog of Folio's words in. */
const SHIPPED = Object.keys(import.meta.glob("../../i18n/locales/folio/*.json"))
  .map((path) => path.replace(/^.*\/([^/]+)\.json$/, "$1"))
  .sort();

/**
 * What each language says, word for word as its catalog has it: a count of one
 * answer as one and of several as several, whatever the "worth it" among them
 * (none of 1 too few, 1 of 2 too few, 1 of 3, none of 1), the answers of the
 * page's level goal (1 of 1) and of its kind of work (3 of 4), and a merged
 * change in its row and in its detail.
 */
const SAID: Record<UiLanguage, { counts: string[]; level: string; cell: string; row: string; merged: RegExp }> = {
  en: {
    counts: ["worth it: 0 of 1 answer, too few to say", "worth it: 1 of 2 answers, too few to say", "worth it: 1 of 3 answers", "worth it: 0 of 1 answer"],
    level: " · worth it: 1 of 1 answer, too few to say",
    cell: " · worth it: 3 of 4 answers",
    row: "Fix · Merged",
    merged: /^Fix · merged \S.*$/,
  },
  de: {
    counts: [
      "hat sich gelohnt: 0 von 1 Antwort, zu wenige für eine Aussage", // i18n-allow: German UI fixture.
      "hat sich gelohnt: 1 von 2 Antworten, zu wenige für eine Aussage", // i18n-allow: German UI fixture.
      "hat sich gelohnt: 1 von 3 Antworten", // i18n-allow: German UI fixture.
      "hat sich gelohnt: 0 von 1 Antwort", // i18n-allow: German UI fixture.
    ],
    level: " · hat sich gelohnt: 1 von 1 Antwort, zu wenige für eine Aussage", // i18n-allow: German UI fixture.
    cell: " · hat sich gelohnt: 3 von 4 Antworten", // i18n-allow: German UI fixture.
    row: "Fehlerbehebung · Zusammengeführt", // i18n-allow: German UI fixture.
    merged: /^Fehlerbehebung · zusammengeführt am \S.*$/, // i18n-allow: German UI fixture.
  },
  es: {
    counts: [
      "valió la pena: 0 de 1 respuesta, muy pocas para decir algo",
      "valió la pena: 1 de 2 respuestas, muy pocas para decir algo",
      "valió la pena: 1 de 3 respuestas",
      "valió la pena: 0 de 1 respuesta",
    ],
    level: " · valió la pena: 1 de 1 respuesta, muy pocas para decir algo",
    cell: " · valió la pena: 3 de 4 respuestas",
    row: "Corrección · Fusionada",
    merged: /^Corrección · fusionado el \S.*$/,
  },
  pt: {
    counts: ["valeu a pena: 0 de 1 resposta, poucas para dizer algo", "valeu a pena: 1 de 2 respostas, poucas para dizer algo", "valeu a pena: 1 de 3 respostas", "valeu a pena: 0 de 1 resposta"],
    level: " · valeu a pena: 1 de 1 resposta, poucas para dizer algo",
    cell: " · valeu a pena: 3 de 4 respostas",
    row: "Correção · Integrado",
    merged: /^Correção · integrada em \S.*$/,
  },
  zh: {
    counts: ["值得：1 个回答中 0 个，太少，还说明不了什么", "值得：2 个回答中 1 个，太少，还说明不了什么", "值得：3 个回答中 1 个", "值得：1 个回答中 0 个"],
    level: " · 值得：1 个回答中 1 个，太少，还说明不了什么",
    cell: " · 值得：4 个回答中 3 个",
    row: "修复 · 已合并",
    merged: /^修复 · 合并于 \S.*$/,
  },
};

/** The counts `SAID[lang].counts` words, in its order. */
const COUNTS = [
  { worth: 0, not_worth: 1, answered: 1, too_few: true, needed: 3 },
  { worth: 1, not_worth: 1, answered: 2, too_few: true, needed: 3 },
  { worth: 1, not_worth: 2, answered: 3, too_few: false, needed: 3 },
  { worth: 0, not_worth: 1, answered: 1, too_few: false, needed: 3 },
];

/** The page in `lang`, with its catalog of Folio's words loaded. */
async function speak(lang: UiLanguage) {
  setUiLanguage(lang);
  await loadLocaleChunk("folio");
}

/** The rows of the weekly question the list shows, every section opened in full. */
function questionRows(): (string | undefined)[] {
  for (const more of screen.queryAllByTestId("folio-view-all")) {
    if (more.getAttribute("aria-expanded") !== "true") fireEvent.click(more);
  }
  return screen
    .queryAllByTestId("folio-row")
    .filter((row) => row.dataset.type === "worth")
    .map((row) => row.dataset.key);
}

/** The kinds of work the pills offer, "all" first. */
async function pills(): Promise<(string | undefined)[]> {
  await screen.findByTestId("folio-inbox");
  return screen.getAllByTestId("folio-kind").map((pill) => pill.dataset.kind);
}

function pick(kind: string | undefined) {
  fireEvent.click(screen.getAllByTestId("folio-kind").find((pill) => pill.dataset.kind === kind)!);
}

/** The weekly question about a goal for level 2 of Harbor Notes, met at a cost. */
function goalQuestion(): FolioWorthQuestion {
  const run = state.worth!.question!;
  return {
    ...run,
    id: "goal-g-level",
    about: "goal",
    ref: "g-level",
    topic: "goal:level",
    facts: { ...run.facts, kind: "level", subject: "2", target: 3, span: 5, state: "met_at_a_cost", title: "" },
  };
}

beforeEach(() => {
  state = worthOverview();
  calls = [];
  failing = null;
  hold = null;
  useEventStore.setState({ activeSection: "folio", toasts: [], assistantName: "Nova" });
  vi.stubGlobal("fetch", backend());
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  setUiLanguage("en");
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
    state.worth = { asking: true, question: null };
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
    // What it is about, each fact once: the kind of work and the day it was merged.
    const about = within(detail).getByTestId("folio-worth-about").textContent ?? "";
    expect(about).toMatch(/^Fix · merged \S.*$/);
    expect(about.match(/merged/gi)).toHaveLength(1);
    // No paragraph explains anything: the facts above the title and that one line are all the text there is.
    expect(Array.from(detail.querySelectorAll("p"), (line) => line.textContent)).toEqual([expect.stringMatching(/^Was it worth it\? · asked .*3 hours ago$/), about]);
    const note = within(detail).getByTestId("folio-worth-note") as HTMLTextAreaElement;
    // As many characters as the backend keeps, which the question says (`note_chars`).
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

  it("takes as long a sentence as the question says the backend keeps", async () => {
    state.worth!.question!.note_chars = 12;
    renderView();
    const pane = await openRow("worth:run-r-dates");
    expect((within(pane).getByTestId("folio-worth-note") as HTMLTextAreaElement).maxLength).toBe(12);
    cleanup();
    // A backend that does not say how long a sentence it keeps leaves the box without a limit, never at none.
    state = worthOverview();
    state.worth!.question!.note_chars = 0;
    renderView();
    const unsaid = await openRow("worth:run-r-dates");
    expect((within(unsaid).getByTestId("folio-worth-note") as HTMLTextAreaElement).hasAttribute("maxlength")).toBe(false);
  });

  it("heads what it is about as a merged change or a goal that was reached", async () => {
    renderView();
    const run = await openRow("worth:run-r-dates");
    expect(within(run).getByRole("heading", { level: 3 }).textContent).toBe("A merged change");
    cleanup();
    state = worthOverview();
    state.worth!.question = goalQuestion();
    renderView();
    const goal = await openRow("worth:goal-g-level");
    expect(within(goal).getByRole("heading", { level: 3 }).textContent).toBe("A goal that was reached");
  });

  it("about a goal, names the goal in its row and its detail, with how it ended", async () => {
    state.worth!.question = goalQuestion();
    renderView();
    const needs = await screen.findByTestId("folio-group-needs");
    const row = within(needs)
      .getAllByTestId("folio-row")
      .find((found) => found.dataset.type === "worth")!;
    // A goal for level 2 reaches level 3, as the goal's own row names it.
    expect(within(row).getByTestId("folio-row-title").textContent).toBe("A question for you: Was “Reach level 3” worth it?");
    expect(within(row).getByTestId("folio-row-facts").textContent).toBe("Met at a cost");
    fireEvent.click(row);
    const detail = within(screen.getByTestId("folio-pane")).getByTestId("folio-worth");
    expect(within(detail).getByRole("heading", { level: 2 }).textContent).toBe("Was “Reach level 3” worth it?");
    cleanup();
    // A level goal whose level the backend did not say is one for level 1, as the goal's own row reads it.
    cleanup();
    state = worthOverview();
    state.worth!.question = { ...goalQuestion(), facts: { ...goalQuestion().facts, subject: "" } };
    renderView();
    const unsaid = (await screen.findAllByTestId("folio-row")).find((found) => found.dataset.type === "worth")!;
    expect(within(unsaid).getByTestId("folio-row-title").textContent).toBe("A question for you: Was “Reach level 2” worth it?");
    cleanup();
    // A kind of goal this page has no words for is named as a goal, never by its key.
    state = worthOverview();
    state.worth!.question = { ...goalQuestion(), facts: { ...goalQuestion().facts, kind: "tidiness" } };
    renderView();
    const other = (await screen.findAllByTestId("folio-row")).find((found) => found.dataset.type === "worth")!;
    expect(within(other).getByTestId("folio-row-title").textContent).toBe("A question for you: Was “Goals Nova set itself” worth it?");
  });

  it("says how a goal ended and the day, once each", async () => {
    state.worth!.question = { ...goalQuestion(), facts: { ...goalQuestion().facts, subject: "1" } };
    renderView();
    const pane = await openRow("worth:goal-g-level");
    const about = within(pane).getByTestId("folio-worth-about").textContent ?? "";
    expect(about).toMatch(/^Met at a cost · ended \S.*$/);
    expect(about.match(/ended/g)).toHaveLength(1);
  });

  it("counts on its project's tab: the tab says as many as Needs you lists", async () => {
    renderView();
    const needs = await screen.findByTestId("folio-group-needs");
    const rows = within(needs).getAllByTestId("folio-row");
    expect(rows.some((row) => row.dataset.type === "worth")).toBe(true);
    const [harbor] = screen.getAllByTestId("folio-tab");
    expect(harbor.dataset.project).toBe("harbor-notes");
    expect(within(harbor).getByTestId("folio-tab-waiting").textContent).toBe(String(rows.length));
  });

  it("about another project, counts on that project's tab and opens the page there when nothing else waits", async () => {
    state.worth!.question!.project = "tide-table";
    renderView();
    await screen.findByTestId("folio-inbox");
    const tab = (key: string) => screen.getAllByTestId("folio-tab").find((found) => found.dataset.project === key)!;
    // Harbor Notes has proposals to approve, so its page opens; the question still shows on its own tab.
    expect(tab("harbor-notes").getAttribute("aria-selected")).toBe("true");
    expect(within(tab("tide-table")).getByTestId("folio-tab-waiting").textContent).toBe("1");
    fireEvent.click(tab("tide-table"));
    const needs = await screen.findByTestId("folio-group-needs");
    expect(within(needs).getAllByTestId("folio-row").map((row) => row.dataset.key)).toEqual(["worth:run-r-dates"]);
    cleanup();
    // With nothing to approve in Harbor Notes, the page opens on the project where the question waits.
    state = worthOverview();
    state.worth!.question!.project = "tide-table";
    state.proposals = state.proposals.filter((proposal) => proposal.project !== "harbor-notes" || proposal.state !== "proposed");
    renderView();
    await screen.findByTestId("folio-inbox");
    expect(tab("tide-table").getAttribute("aria-selected")).toBe("true");
    expect(within(tab("harbor-notes")).queryByTestId("folio-tab-waiting")).toBeNull();
    expect(screen.getAllByTestId("folio-row").filter((row) => row.dataset.type === "worth")).toHaveLength(1);
  });

  it("says a refused answer beside its buttons in the person's language, never in a toast", async () => {
    failing = [409, { code: "not_open", message: "this question is not open any more" }];
    renderView();
    const pane = await openRow("worth:run-r-dates");
    fireEvent.click(within(pane).getByTestId("folio-worth-yes"));
    expect((await within(pane).findByRole("alert")).textContent).toBe("This question is closed: it was answered already, or its time is up.");
    expect(writes()[0].body).toEqual({ question: "run-r-dates", answer: "worth", note: "" });
    expect(useEventStore.getState().toasts).toEqual([]);
  });

  it("says each refusal by its code, the longest sentence in the page's own numbers", async () => {
    const said: Record<string, string> = {
      wrong_answer: "The answer is “Worth it” or “Not worth it”.",
      too_long: "The sentence is longer than 1,000 characters.",
      no_question: "This question is not there any more.",
      not_open: "This question is closed: it was answered already, or its time is up.",
    };
    for (const [code, line] of Object.entries(said)) {
      failing = [409, { code, message: "an English sentence" }];
      renderView();
      const pane = await openRow("worth:run-r-dates");
      fireEvent.click(within(pane).getByTestId("folio-worth-no"));
      expect((await within(pane).findByRole("alert")).textContent, code).toBe(line);
      cleanup();
    }
  });

  it("says a refusal in German on a German page", async () => {
    setUiLanguage("de");
    await loadLocaleChunk("folio");
    failing = [409, { code: "not_open", message: "this question is not open any more" }];
    renderView();
    const pane = await openRow("worth:run-r-dates");
    fireEvent.click(within(pane).getByTestId("folio-worth-yes"));
    expect((await within(pane).findByRole("alert")).textContent).toBe(
      "Diese Frage ist geschlossen: Sie wurde schon beantwortet, oder ihre Zeit ist um.", // i18n-allow: German UI fixture.
    );
    cleanup();
    failing = [409, { code: "too_long", message: "the sentence is longer than 1000 characters" }];
    renderView();
    const again = await openRow("worth:run-r-dates");
    fireEvent.click(within(again).getByTestId("folio-worth-yes"));
    expect((await within(again).findByRole("alert")).textContent).toBe("Der Satz ist länger als 1.000 Zeichen."); // i18n-allow: German UI fixture.
  });

  it("falls back to the backend's sentence for a refusal it has no words for", async () => {
    failing = [409, { code: "something_new", message: "a reason this page does not know yet" }];
    renderView();
    const pane = await openRow("worth:run-r-dates");
    fireEvent.click(within(pane).getByTestId("folio-worth-yes"));
    expect((await within(pane).findByRole("alert")).textContent).toBe("a reason this page does not know yet");
    cleanup();
    failing = [409, "an older backend's sentence"];
    renderView();
    const again = await openRow("worth:run-r-dates");
    fireEvent.click(within(again).getByTestId("folio-worth-yes"));
    expect((await within(again).findByRole("alert")).textContent).toBe("an older backend's sentence");
  });

  it("says a refused Stop asking beside the question", async () => {
    failing = [403, "Only the person at the app's window can do this."];
    renderView();
    const pane = await openRow("worth:run-r-dates");
    fireEvent.click(within(pane).getByTestId("folio-worth-stop"));
    expect((await within(pane).findByRole("alert")).textContent).toBe("Only the person at the app's window can do this.");
    expect(within(pane).getByTestId("folio-worth")).toBeTruthy();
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

  it("is switched on again in a kind of work's detail too", async () => {
    state.worth = { asking: false, question: null };
    renderView();
    const cell = await openRow("cell:scout:fix:1");
    expect(within(cell).getByTestId("folio-worth-off").textContent).toContain("You switched off the weekly question about worth.");
    fireEvent.click(within(cell).getByTestId("folio-worth-on"));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ asking: true });
  });

  it("says a refused Ask again where it was asked", async () => {
    state.worth = { asking: false, question: null };
    failing = [403, "Only the person at the app's window can do this."];
    renderView();
    const goal = await openRow("goal:g-level");
    fireEvent.click(within(goal).getByTestId("folio-worth-on"));
    expect((await within(goal).findByRole("alert")).textContent).toBe("Only the person at the app's window can do this.");
    expect(within(goal).getByTestId("folio-worth-off")).toBeTruthy();
  });
});

/** Holds every `POST /worth` until the returned function lets it answer. */
function holdTheBackend(): () => void {
  let release = () => {};
  hold = new Promise<void>((resolve) => {
    release = () => {
      hold = null;
      resolve();
    };
  });
  return () => release();
}

describe("an action on its way", () => {
  /** Whether each control of the question's detail is disabled: the two answers, the sentence, Stop asking. */
  const disabled = (detail: HTMLElement) =>
    ["folio-worth-yes", "folio-worth-no", "folio-worth-note", "folio-worth-stop"].map((id) => (within(detail).getByTestId(id) as HTMLButtonElement).disabled);

  it("takes no answer while Stop asking is on its way", async () => {
    const release = holdTheBackend();
    renderView();
    const detail = within(await openRow("worth:run-r-dates")).getByTestId("folio-worth");
    expect(disabled(detail)).toEqual([false, false, false, false]);
    fireEvent.click(within(detail).getByTestId("folio-worth-stop"));
    await waitFor(() => expect(disabled(detail)).toEqual([true, true, true, true]));
    fireEvent.click(within(detail).getByTestId("folio-worth-yes"));
    fireEvent.click(within(detail).getByTestId("folio-worth-no"));
    release();
    await waitFor(() => expect(screen.queryByTestId("folio-worth")).toBeNull());
    expect(writes().map((call) => call.body)).toEqual([{ asking: false }]);
  });

  it("takes one answer, and no Stop asking while it is on its way", async () => {
    const release = holdTheBackend();
    renderView();
    const detail = within(await openRow("worth:run-r-dates")).getByTestId("folio-worth");
    fireEvent.click(within(detail).getByTestId("folio-worth-yes"));
    await waitFor(() => expect(disabled(detail)).toEqual([true, true, true, true]));
    fireEvent.click(within(detail).getByTestId("folio-worth-no"));
    fireEvent.click(within(detail).getByTestId("folio-worth-stop"));
    release();
    await waitFor(() => expect(screen.queryByTestId("folio-worth")).toBeNull());
    expect(writes().map((call) => call.body)).toEqual([{ question: "run-r-dates", answer: "worth", note: "" }]);
  });

  it("takes Ask again once while it is on its way", async () => {
    state.worth = { asking: false, question: null };
    const release = holdTheBackend();
    renderView();
    const goal = await openRow("goal:g-level");
    const again = within(goal).getByTestId("folio-worth-on") as HTMLButtonElement;
    expect(again.disabled).toBe(false);
    fireEvent.click(again);
    await waitFor(() => expect(again.disabled).toBe(true));
    release();
    await waitFor(() => expect(within(screen.getByTestId("folio-pane")).queryByTestId("folio-worth-off")).toBeNull());
    expect(writes().map((call) => call.body)).toEqual([{ asking: true }]);
  });
});

describe("the answers, counted", () => {
  it("stand beside how a goal ended, with too few said as such, and a resting kind says until when", async () => {
    renderView();
    const met = await openRow("goal:g-nudges");
    expect(within(met).getByTestId("folio-goal-state").textContent).toBe("Met · worth it: 0 of 2 answers, too few to say");
    expect(within(met).getByTestId("folio-worth-rest").textContent).toMatch(/^Not worth it twice in a row: Nova sets no goal of this kind until .+\.$/);
    // The question is on: nothing says it was switched off, and nothing offers to ask again.
    expect(within(met).queryByTestId("folio-worth-off")).toBeNull();
    expect(within(met).queryByTestId("folio-worth-on")).toBeNull();
    fireEvent.click(screen.getByTestId("folio-back"));
    const level = await openRow("goal:g-level");
    // One answer is "1 answer"; the count is part of the state's text, so the two wrap as one line, never two columns.
    const counted = within(level).getByTestId("folio-goal-worth");
    expect(counted.textContent).toBe(" · worth it: 1 of 1 answer, too few to say");
    expect(counted.parentElement?.tagName).toBe("SPAN");
    expect(counted.parentElement?.textContent).toBe("Open · worth it: 1 of 1 answer, too few to say");
    expect(counted.parentElement?.parentElement).toBe(within(level).getByTestId("folio-goal-state"));
    expect(within(level).queryByTestId("folio-worth-rest")).toBeNull();
    fireEvent.click(screen.getByTestId("folio-back"));
    const source = await openRow("goal:g-source");
    expect(within(source).queryByTestId("folio-goal-worth")).toBeNull();
  });

  it("say one answer as one, in every language", async () => {
    expect(Object.keys(SAID).sort(), "every language the page ships is checked").toEqual(SHIPPED);
    for (const lang of SHIPPED as UiLanguage[]) {
      await speak(lang);
      renderView();
      const level = await openRow("goal:g-level");
      expect(within(level).getByTestId("folio-goal-worth").textContent, lang).toBe(SAID[lang].level);
      fireEvent.click(screen.getByTestId("folio-back"));
      const cell = await openRow("cell:scout:fix:1");
      expect(within(cell).getByTestId("folio-cell-worth").textContent, lang).toBe(SAID[lang].cell);
      cleanup();
    }
  });

  it("say several answers as several and one as one, whatever the worth it among them, in every language", async () => {
    for (const lang of SHIPPED as UiLanguage[]) {
      await speak(lang);
      expect(
        COUNTS.map((counted) => worthCount(translate, counted)),
        lang,
      ).toEqual(SAID[lang].counts);
    }
  });

  it("say nothing when a row holds no answer", async () => {
    state.record[0].worth.goals[0] = { kind: "level", worth: 0, not_worth: 0, answered: 0, too_few: true, needed: 3, rest_until_ms: 0 };
    state.record[0].worth.cells[2] = { source: "scout", kind: "fix", level: 1, worth: 0, not_worth: 0, answered: 0, too_few: true, needed: 3 };
    renderView();
    const level = await openRow("goal:g-level");
    expect(within(level).queryByTestId("folio-goal-worth")).toBeNull();
    fireEvent.click(screen.getByTestId("folio-back"));
    const cell = await openRow("cell:scout:fix:1");
    expect(within(cell).queryByTestId("folio-cell-worth")).toBeNull();
  });

  it("say nothing of a rest whose day has passed while the page stood open", async () => {
    state.record[0].worth.goals[1].rest_until_ms = Date.now() - 1000;
    renderView();
    const met = await openRow("goal:g-nudges");
    expect(within(met).getByTestId("folio-goal-worth").textContent).toBe(" · worth it: 0 of 2 answers, too few to say");
    expect(within(met).queryByTestId("folio-worth-note-line")).toBeNull();
  });

  it("with the question switched off, a resting kind says both until when it rests and how to ask again", async () => {
    state.worth = { asking: false, question: null };
    renderView();
    const met = await openRow("goal:g-nudges");
    expect(within(met).getByTestId("folio-worth-rest")).toBeTruthy();
    expect(within(met).getByTestId("folio-worth-off").textContent).toContain("You switched off the weekly question about worth.");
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

describe("a merged change, in every language", () => {
  it("is called merged in its row and in its detail with the words of its catalog", async () => {
    for (const lang of SHIPPED as UiLanguage[]) {
      await speak(lang);
      renderView();
      const needs = await screen.findByTestId("folio-group-needs");
      const row = within(needs)
        .getAllByTestId("folio-row")
        .find((found) => found.dataset.type === "worth")!;
      expect(within(row).getByTestId("folio-row-facts").textContent, lang).toBe(SAID[lang].row);
      fireEvent.click(row);
      expect(within(screen.getByTestId("folio-pane")).getByTestId("folio-worth-about").textContent, lang).toMatch(SAID[lang].merged);
      cleanup();
    }
  });
});

describe("the days on screen", () => {
  /** 30 December 2026 at noon UTC: the page's "now". At noon a date reads the same in most time zones; the test reads them in UTC. */
  const NOW = Date.UTC(2026, 11, 30, 12);
  let zone: string | undefined;

  beforeAll(() => {
    zone = process.env.TZ;
    process.env.TZ = "UTC";
  });

  afterAll(() => {
    if (zone === undefined) delete process.env.TZ;
    else process.env.TZ = zone;
  });

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOW);
    // Merged two days ago, asked three hours ago; the "fewer follow-up orders" kind rests twenty days more.
    state = worthOverview(NOW);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  /** What each language says of the days, word for word: a change merged on 28 December 2026, a goal that ended that day, and a rest until 19 January 2027. */
  const DAYS: Partial<Record<UiLanguage, { run: string; goal: string; rest: string }>> = {
    en: {
      run: "Fix · merged Dec 28, 2026",
      goal: "Met at a cost · ended Dec 28, 2026",
      rest: "Not worth it twice in a row: Nova sets no goal of this kind until Jan 19, 2027.",
    },
    de: {
      run: "Fehlerbehebung · zusammengeführt am 28. Dez. 2026", // i18n-allow: German UI fixture.
      goal: "Erreicht, mit Einbußen · beendet am 28. Dez. 2026", // i18n-allow: German UI fixture.
      rest: "Zweimal hintereinander nicht gelohnt: Nova setzt bis 19. Jan. 2027 kein Ziel dieser Art.", // i18n-allow: German UI fixture.
    },
  };

  it("say the day a change was merged, a goal ended and a rest ends", async () => {
    for (const [lang, said] of Object.entries(DAYS) as [UiLanguage, { run: string; goal: string; rest: string }][]) {
      await speak(lang);
      renderView();
      const row = (await screen.findAllByTestId("folio-row")).find((found) => found.dataset.type === "worth")!;
      expect(within(row).getByTestId("folio-row-when").textContent, lang).toMatch(/ 3 /);
      fireEvent.click(row);
      expect(within(screen.getByTestId("folio-pane")).getByTestId("folio-worth-about").textContent, lang).toBe(said.run);
      fireEvent.click(screen.getByTestId("folio-back"));
      const rest = await openRow("goal:g-nudges");
      expect(within(rest).getByTestId("folio-worth-rest").textContent, lang).toBe(said.rest);
      cleanup();
      state = worthOverview(NOW);
      state.worth!.question = goalQuestion();
      renderView();
      const goal = await openRow("worth:goal-g-level");
      expect(within(goal).getByTestId("folio-worth-about").textContent, lang).toBe(said.goal);
      cleanup();
      state = worthOverview(NOW);
    }
  });

  it("say when it was asked, in its row and its detail", async () => {
    renderView();
    const row = (await screen.findAllByTestId("folio-row")).find((found) => found.dataset.type === "worth")!;
    expect(within(row).getByTestId("folio-row-when").textContent).toBe(" · asked 3 hours ago");
    fireEvent.click(row);
    const detail = within(screen.getByTestId("folio-pane")).getByTestId("folio-worth");
    expect(detail.querySelector("p")?.textContent).toBe("Was it worth it? · asked 3 hours ago");
  });

  /**
   * Every kind of goal, ended either way it can reach its target, with the facts exactly as
   * the backend sends them for it (test_folio_worth.py, "a question about a goal carries
   * what the goal was"): what the row and the detail call it and how it ended, word for word.
   */
  const GOALS: { facts: Record<string, unknown>; name: string; ended: string }[] = [
    { facts: { kind: "level", subject: "3", target: 4, span: 6, state: "met" }, name: "Reach level 4", ended: "Met" },
    { facts: { kind: "level", subject: "3", target: 4, span: 6, state: "met_at_a_cost" }, name: "Reach level 4", ended: "Met at a cost" },
    { facts: { kind: "source", subject: "issue", target: 2, span: 8, state: "met" }, name: "Propose better work", ended: "Met" },
    { facts: { kind: "source", subject: "issue", target: 2, span: 8, state: "met_at_a_cost" }, name: "Propose better work", ended: "Met at a cost" },
    { facts: { kind: "nudges", subject: "", target: 1, span: 7, state: "met" }, name: "Need fewer follow-up orders", ended: "Met" },
    { facts: { kind: "nudges", subject: "", target: 1, span: 7, state: "met_at_a_cost" }, name: "Need fewer follow-up orders", ended: "Met at a cost" },
  ];

  it.each(GOALS)("name a goal of every kind and say how it ended, either way, word for word: $name, $ended", async ({ facts, name, ended }) => {
    const kind = String(facts.kind);
    state.worth!.question = { ...goalQuestion(), id: `goal-g-${kind}`, ref: `g-${kind}`, topic: `goal:${kind}`, facts: facts as FolioWorthQuestion["facts"] };
    renderView();
    const row = (await screen.findAllByTestId("folio-row")).find((found) => found.dataset.type === "worth")!;
    expect(row.dataset.key).toBe(`worth:goal-g-${kind}`);
    expect(within(row).getByTestId("folio-row-title").textContent).toBe(`A question for you: Was “${name}” worth it?`);
    expect(within(row).getByTestId("folio-row-facts").textContent).toBe(ended);
    expect(within(row).getByTestId("folio-row-when").textContent).toBe(" · asked 3 hours ago");
    // A goal adds no kind of work to the pills, whatever its kind.
    expect(await pills()).not.toContain(kind);
    fireEvent.click(row);
    const detail = within(screen.getByTestId("folio-pane")).getByTestId("folio-worth");
    expect(within(detail).getByRole("heading", { level: 2 }).textContent).toBe(`Was “${name}” worth it?`);
    expect(within(detail).getByRole("heading", { level: 3 }).textContent).toBe("A goal that was reached");
    expect(within(detail).getByTestId("folio-worth-about").textContent).toBe(`${ended} · ended Dec 28, 2026`);
  });

  /** Merged changes of three kinds of work from three sources at three levels, none the fixture's own, with the facts as the backend sends them. */
  const RUNS: { topic: string; facts: Record<string, unknown>; said: string }[] = [
    { topic: "cell:issue/test/3", facts: { title: "Work from issue at level 3", kind: "test" }, said: "Missing test" },
    { topic: "cell:idea/chore/2", facts: { title: "Work from idea at level 2", kind: "chore" }, said: "Upkeep" },
    { topic: "cell:signal/feature/4", facts: { title: "Work from signal at level 4", kind: "feature" }, said: "Feature" },
  ];

  it.each(RUNS)("name a merged change by its title and its own kind of work, word for word: $said", async ({ topic, facts, said }) => {
    const kind = String(facts.kind);
    state.worth!.question = { ...state.worth!.question!, id: `run-r-${kind}`, ref: `r-${kind}`, topic, facts: facts as FolioWorthQuestion["facts"] };
    renderView();
    const row = (await screen.findAllByTestId("folio-row")).find((found) => found.dataset.type === "worth")!;
    expect(within(row).getByTestId("folio-row-title").textContent).toBe(`A question for you: Was “${String(facts.title)}” worth it?`);
    expect(within(row).getByTestId("folio-row-facts").textContent).toBe(`${said} · Merged`);
    // It stands under its own kind of work and under no other.
    pick(kind);
    expect(questionRows()).toEqual([`worth:run-r-${kind}`]);
    pick("fix");
    expect(questionRows()).toEqual([]);
    pick("all");
    fireEvent.click(screen.getAllByTestId("folio-row").find((found) => found.dataset.type === "worth")!);
    const detail = within(screen.getByTestId("folio-pane")).getByTestId("folio-worth");
    expect(within(detail).getByRole("heading", { level: 2 }).textContent).toBe(`Was “${String(facts.title)}” worth it?`);
    expect(within(detail).getByRole("heading", { level: 3 }).textContent).toBe("A merged change");
    expect(within(detail).getByTestId("folio-worth-about").textContent).toBe(`${said} · merged Dec 28, 2026`);
  });

  it("say no day when the backend gave none", async () => {
    state.worth!.question!.finished_ms = 0;
    renderView();
    const run = await openRow("worth:run-r-dates");
    expect(within(run).getByTestId("folio-worth-about").textContent).toBe("Fix · Merged");
    cleanup();
    state = worthOverview(NOW);
    state.worth!.question = { ...goalQuestion(), finished_ms: 0 };
    renderView();
    const goal = await openRow("worth:goal-g-level");
    expect(within(goal).getByTestId("folio-worth-about").textContent).toBe("Met at a cost");
  });
});

describe("the kinds of work", () => {
  it("keep the question about a change under its own kind of work, and under no other", async () => {
    renderView();
    const kinds = await pills();
    expect(kinds).toContain("fix");
    pick("fix");
    expect(questionRows()).toEqual(["worth:run-r-dates"]);
    for (const other of kinds.filter((kind) => kind !== "all" && kind !== "fix")) {
      pick(other);
      expect(questionRows(), other).toEqual([]);
    }
    pick("all");
    expect(questionRows()).toEqual(["worth:run-r-dates"]);
  });

  it("gain none from a question about a goal, which stands under All only", async () => {
    state.worth!.question = null;
    renderView();
    const without = await pills();
    cleanup();
    state = worthOverview();
    state.worth!.question = goalQuestion();
    renderView();
    expect(await pills()).toEqual(without);
    for (const kind of without.filter((name) => name !== "all")) {
      pick(kind);
      expect(questionRows(), kind).toEqual([]);
    }
    pick("all");
    expect(questionRows()).toEqual(["worth:goal-g-level"]);
  });
});

describe("the contract", () => {
  it("reads the question and the counts, with the question on and nothing asked when the backend says nothing", () => {
    const empty = normalizeOverview({ record: [{ project: "k" }] });
    expect(empty.worth).toEqual({ asking: true, question: null });
    expect(empty.record[0].worth).toEqual({ goals: [], cells: [] });
    const read = normalizeOverview({
      worth: { asking: false, question: { id: "goal-g1", project: "k", about: "goal", ref: "g1", facts: { kind: "level", subject: "2" } } },
      record: [{ project: "k", worth: { goals: [{ kind: "level", worth: 2, not_worth: 1, answered: 3, too_few: false, needed: 3, rest_until_ms: 5 }] } }],
    });
    expect(read.worth?.asking).toBe(false);
    expect(read.worth?.question?.about).toBe("goal");
    expect(read.worth?.question?.facts.subject).toBe("2");
    expect(read.record[0].worth.goals[0]).toEqual({ kind: "level", worth: 2, not_worth: 1, answered: 3, too_few: false, needed: 3, rest_until_ms: 5 });
    // Every field of the question and of a count, as the backend sends it.
    const facts = { kind: "level", subject: "2", target: 3, span: 5, state: "met", title: "" };
    const question = { id: "goal-g1", project: "k", about: "goal", ref: "g1", topic: "goal:level", facts, finished_ms: 10, asked_ms: 20, until_ms: 30, note_chars: 900 };
    const cell = { source: "scout", kind: "fix", level: 3, worth: 1, not_worth: 2, answered: 3, too_few: false, needed: 4 };
    const whole = normalizeOverview({ worth: { asking: true, question }, record: [{ project: "k", worth: { cells: [cell] } }] });
    expect(whole.worth).toEqual({ asking: true, question });
    expect(whole.record[0].worth.cells).toEqual([cell]);
    // A count that does not say whether it is too few reads as too few, never as enough to say anything.
    const unsaid = normalizeOverview({ record: [{ project: "k", worth: { cells: [{ source: "scout", kind: "fix", level: 1, worth: 3, not_worth: 0, answered: 3 }] } }] });
    expect(unsaid.record[0].worth.cells[0].too_few).toBe(true);
  });
});
