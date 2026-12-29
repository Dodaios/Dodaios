/**
 * The charter of a project, as one plain list: reached from the project's
 * head, it says in one quiet line of facts whether anything is in force and
 * counts what the draft kept as "x of n". Under the decision stands one field
 * for a line of the person's own, a row of small buttons that picks a list,
 * and the five lists, each a quiet label over one bordered container whose
 * rows are a state icon, the line and one line of facts, the newest first. A
 * row opens over the list with the passage and the file it rests on, and the
 * person's reword and remove. Every change is sent with the stamp of what the
 * person read; a refusal is said in words beside the control that caused it.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { FolioView } from "@/views/FolioView";
import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import { CHARTER_SECTIONS, type Charter, type CharterLine } from "@/lib/folioCharterApi";
import { useEventStore } from "@/store/events";
import { workingOverview } from "@/views/folio/testFixtures";

type Call = { url: string; method: string; body: Record<string, unknown> | undefined };

const MINUTE = 60_000;

/**
 * The time the test starts at, read once. A fixture takes every time it needs from it, as the
 * rows of one draft share the draft's time; reading the clock once per row would give rows of
 * one fixture different times whenever a millisecond passed between them, and their order
 * (the newest first) to chance.
 */
let start: number;

const drafted = (id: string, text: string, quote: string, at_ms = start - MINUTE): CharterLine => ({
  id,
  text,
  by: "folio",
  file: "README.md",
  quote,
  change: "",
  at_ms,
});

const noLines = () => Object.fromEntries(CHARTER_SECTIONS.map((s) => [s, []])) as unknown as Charter["sections"];

function charterOf(state: Charter["state"], over: Partial<Charter> = {}): Charter {
  const sections = noLines();
  const madeAt = start - MINUTE;
  if (state !== "none") {
    sections.audience = [drafted("a1", "Field engineers who work offline.", "field engineers who work without a network")];
    sections.limits = [
      drafted("l1", "No change may need a server of our own.", "It runs without servers of our own."),
      drafted("l2", "Every feature works on three operating systems.", "It works on Windows, macOS and Linux."),
    ];
  }
  const waits = state === "draft" || state === "amendment";
  return {
    project: "harbor-notes",
    state,
    in_force: state === "confirmed" || state === "amendment",
    stamp: 100,
    revision: "a".repeat(40),
    confirmed_ms: state === "confirmed" || state === "amendment" ? start - 3_600_000 : 0,
    drafted_ms: state === "none" ? 0 : madeAt,
    changed_ms: waits ? madeAt : 0,
    sections,
    removed: noLines(),
    missing: state === "none" ? [] : ["docs_index", "decisions"],
    drafted: state === "none" ? 0 : 4,
    kept: state === "none" ? 0 : 3,
    ...over,
  };
}

let charter: Charter;
let calls: Call[];
let failing: Record<string, [number, string]>;

/** The charter routes as the backend answers them (dodaios/folio/charter.py), in memory. */
function backend() {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const body = typeof init?.body === "string" ? (JSON.parse(init.body) as Record<string, unknown>) : undefined;
    calls.push({ url, method, body });
    const json = (payload: unknown, status = 200) => new Response(JSON.stringify(payload), { status });
    for (const [suffix, [status, detail]] of Object.entries(failing)) {
      if (url.endsWith(suffix) && method !== "GET") return json({ detail }, status);
    }
    if (url === "/api/folio") return json(workingOverview());
    const match = /^\/api\/folio\/projects\/([^/]+)\/charter(\/\w+)?$/.exec(url);
    if (!match) return json({ detail: "Not found" }, 404);
    if (match[1] !== "harbor-notes") return json(charterOf("none", { project: match[1] }));
    const now = Date.now();
    if (method === "POST" && match[2] === "/draft") charter = charterOf("draft", { stamp: charter.stamp + 1 });
    if (method === "POST" && match[2] === "/confirm") {
      charter = { ...charter, state: "confirmed", in_force: true, confirmed_ms: now, changed_ms: 0, removed: noLines(), stamp: charter.stamp + 1 };
    }
    if (method === "POST" && match[2] === "/discard") {
      // What waits goes; what the last reading of the files found stays on the page (charter.page()).
      const { drafted_ms, drafted: count, kept, missing } = charter;
      charter = { ...charterOf(charter.in_force ? "confirmed" : "none"), drafted_ms, drafted: count, kept, missing, stamp: charter.stamp + 1 };
    }
    if (method === "PUT") {
      const sent = body!.sections as Record<string, { id: string; text: string }[]>;
      const before = new Map(CHARTER_SECTIONS.flatMap((s) => charter.sections[s]).map((line) => [line.id, line]));
      const sections = Object.fromEntries(
        CHARTER_SECTIONS.map((s) => [
          s,
          sent[s].map((row, n): CharterLine => {
            const old = before.get(row.id);
            return old && old.text === row.text
              ? old
              : {
                  id: row.id || `${s}-own-${n}`,
                  text: row.text,
                  by: "person",
                  file: old?.file ?? "",
                  quote: old?.quote ?? "",
                  change: charter.in_force ? (old ? "changed" : "new") : "",
                  at_ms: now,
                };
          }),
        ]),
      ) as Charter["sections"];
      charter = { ...charter, state: charter.in_force ? "amendment" : "draft", sections, changed_ms: now, stamp: charter.stamp + 1 };
    }
    return json(charter);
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

async function openCharter(): Promise<HTMLElement> {
  renderView();
  fireEvent.click(await screen.findByTestId("folio-charter-open"));
  const page = await screen.findByTestId("folio-charter");
  await within(page).findByTestId("folio-charter-facts");
  return page;
}

const sent = (suffix: string) => calls.filter((c) => c.method !== "GET" && c.url.endsWith(suffix));
const section = (page: HTMLElement, name: string) => within(page).getByTestId(`folio-charter-${name}`);
const rows = (list: HTMLElement) => within(list).queryAllByTestId("folio-charter-line");
/** A row's line as a sighted person reads it: the screen reader's state word left out. */
const title = (row: HTMLElement) => {
  const node = within(row).getByTestId("folio-charter-line-title").cloneNode(true) as HTMLElement;
  node.querySelectorAll(".sr-only").forEach((hidden) => hidden.remove());
  return node.textContent?.trim();
};
const titles = (list: HTMLElement) => rows(list).map(title);
const meta = (row: HTMLElement) => within(row).getByTestId("folio-charter-line-meta").textContent;

async function openLine(list: HTMLElement, at: number): Promise<HTMLElement> {
  fireEvent.click(rows(list)[at]);
  return screen.findByTestId("folio-charter-detail");
}

async function closeLine(): Promise<void> {
  fireEvent.click(within(screen.getByTestId("folio-charter-detail")).getByTestId("folio-charter-detail-back"));
  await waitFor(() => expect(screen.queryByTestId("folio-charter-detail")).toBeNull());
}

/** Back to the work, then the charter once more: the page is made anew, the actions are not. */
async function leaveAndOpenAgain(before: HTMLElement): Promise<HTMLElement> {
  fireEvent.click(screen.getByTestId("folio-charter-back"));
  await screen.findByTestId("folio-project");
  fireEvent.click(screen.getByTestId("folio-charter-open"));
  const page = await screen.findByTestId("folio-charter");
  await within(page).findByTestId("folio-charter-facts");
  expect(before.isConnected).toBe(false);
  return page;
}

const CHANGED = "The charter changed since you read it. Look at it once more, then decide.";

/** A catalog key that reached the screen unresolved. */
function rawKeys(): string[] {
  const found = new Set<string>();
  const scan = (text: string | null) => {
    for (const match of (text ?? "").matchAll(/\bfolio\.[a-z0-9_]+(?:\.[a-z0-9_]+)*/g)) found.add(match[0]);
  };
  scan(document.body.textContent);
  for (const element of document.body.querySelectorAll("[title], [aria-label], [placeholder]")) {
    for (const name of ["title", "aria-label", "placeholder"]) scan(element.getAttribute(name));
  }
  return [...found];
}

beforeAll(async () => {
  setUiLanguage("en");
  await loadLocaleChunk("folio");
});

beforeEach(() => {
  // The clock moves on between any two reads, as it can on a slow or loaded machine: a test
  // whose fixture read it twice and relied on getting the same time back fails here every run.
  let clock = Date.now();
  vi.spyOn(Date, "now").mockImplementation(() => (clock += 1));
  start = Date.now();
  charter = charterOf("draft");
  calls = [];
  failing = {};
  useEventStore.setState({ activeSection: "folio", toasts: [], assistantName: "Nova" });
  vi.stubGlobal("fetch", backend());
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the way to the charter", () => {
  it("stands on the project's head and says when a draft waits", async () => {
    renderView();
    const link = await screen.findByTestId("folio-charter-open");
    await waitFor(() => expect(link.dataset.state).toBe("draft"));
    expect(link.textContent).toContain("Charter");
    expect(link.textContent).toContain("A draft waits for you");
    // The project's work is still what the page shows until the person opens the charter.
    expect(screen.getByTestId("folio-project")).toBeTruthy();
    expect(screen.queryByTestId("folio-charter")).toBeNull();
  });

  it("opens in place of the project's work and leads back to it", async () => {
    await openCharter();
    expect(screen.queryByTestId("folio-project")).toBeNull();
    fireEvent.click(screen.getByTestId("folio-charter-back"));
    expect(await screen.findByTestId("folio-project")).toBeTruthy();
    expect(screen.queryByTestId("folio-charter")).toBeNull();
  });
});

describe("the page reads as one list", () => {
  it("says in one line of facts that nothing is in force, and counts what the draft kept as x of n", async () => {
    const page = await openCharter();
    const facts = within(page).getByTestId("folio-charter-facts");
    expect(facts.dataset.state).toBe("draft");
    expect(facts.textContent).toBe(
      "Harbor Notes · A draft waits for you · nothing in force until you confirm it · 3 of 4 drafted lines kept · drafted 1 minute ago",
    );
    expect(within(page).getByTestId("folio-charter-missing").textContent).toBe(
      "Not found in this project: an index of the docs, decision records.",
    );
    // No explanatory paragraph and no percentage on the page.
    expect(page.textContent).not.toMatch(/%/);
    // The only sentences outside the lists are the two lines of facts; an empty list says so in its container.
    const paragraphs = [...page.querySelectorAll("p")].map((p) => p.dataset.testid);
    expect(paragraphs.filter((id) => id !== "folio-charter-empty")).toEqual(["folio-charter-facts", "folio-charter-missing"]);
    expect(rawKeys()).toEqual([]);
  });

  it("shows every list as a quiet label over one container, a line as one row with an icon, a title and a line of facts", async () => {
    const page = await openCharter();
    const limits = section(page, "limits");
    expect(within(limits).getByRole("heading", { name: "Hard limits" })).toBeTruthy();
    expect(titles(limits)).toEqual(["No change may need a server of our own.", "Every feature works on three operating systems."]);
    const first = rows(limits)[0];
    expect(meta(first)).toBe("README.md · drafted 1 minute ago");
    expect(within(first).getByTestId("folio-charter-line-title").textContent).toBe("Waits for you: No change may need a server of our own.");
    expect(within(first).getByTestId("folio-charter-line-icon").querySelector("svg")).toBeTruthy();
    // A row is one button: nothing to press inside it, and the passage waits in its detail.
    expect(first.tagName).toBe("BUTTON");
    expect(first.querySelectorAll("button, a, input").length).toBe(0);
    expect(limits.textContent).not.toContain("It runs without servers of our own.");
    // A list without a line says so inside its container.
    expect(within(section(page, "jobs")).getByTestId("folio-charter-empty").textContent).toBe("No line yet.");
    expect(within(page).getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Who it is for",
      "Jobs it takes off people",
      "What it stands for",
      "Hard limits",
      "What it deliberately is not",
    ]);
    expect(rawKeys()).toEqual([]);
  });

  it("puts the newest line first and a line without a time last", async () => {
    const now = start;
    charter = charterOf("draft");
    charter.sections.limits = [
      drafted("old", "An old line.", "It runs without servers of our own.", now - 3 * 86_400_000),
      drafted("timeless", "A line stored before lines had a time.", "It works on Windows, macOS and Linux.", 0),
      { ...drafted("own", "Your newest line.", "", now - 5 * MINUTE), by: "person", file: "", quote: "" },
      drafted("mid", "A line from yesterday.", "It works on Windows, macOS and Linux.", now - 86_400_000),
    ];
    const page = await openCharter();
    const limits = section(page, "limits");
    expect(titles(limits)).toEqual(["Your newest line.", "A line from yesterday.", "An old line.", "A line stored before lines had a time."]);
    expect(rows(limits).map(meta)).toEqual([
      "Your line · written 5 minutes ago",
      "README.md · drafted yesterday",
      "README.md · drafted 3 days ago",
      "README.md",
    ]);
  });

  it("shows six rows of a list until the person asks for all of them", async () => {
    charter = charterOf("draft");
    charter.sections.principles = Array.from({ length: 8 }, (_, n) =>
      drafted(`p${n}`, `Principle ${n + 1}.`, "Proj is a pocket calculator.", start - (n + 1) * MINUTE),
    );
    const page = await openCharter();
    const principles = section(page, "principles");
    expect(titles(principles)).toEqual(["Principle 1.", "Principle 2.", "Principle 3.", "Principle 4.", "Principle 5.", "Principle 6."]);
    // Only a list with more than six rows has the link.
    expect(within(page).getAllByTestId("folio-charter-view-all")).toHaveLength(1);
    const all = within(principles).getByTestId("folio-charter-view-all");
    expect(all.textContent).toBe("View all");
    fireEvent.click(all);
    expect(rows(principles)).toHaveLength(8);
    expect(all.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(within(principles).getByTestId("folio-charter-view-all"));
    expect(rows(principles)).toHaveLength(6);
  });

  it("filters by one small button at a time, and the field adds to the list it picked", async () => {
    const page = await openCharter();
    const pills = within(page).getAllByTestId("folio-charter-pill");
    expect(pills.map((pill) => pill.textContent)).toEqual(["All", "Audience", "Jobs", "Principles", "Hard limits", "Is not"]);
    expect(pills.filter((pill) => pill.getAttribute("aria-pressed") === "true").map((pill) => pill.dataset.section)).toEqual(["all"]);
    // No count on a pill.
    for (const pill of pills) expect(pill.textContent).not.toMatch(/\d/);

    fireEvent.click(pills[1]);
    expect(within(page).getByTestId("folio-charter-lists").querySelectorAll("section")).toHaveLength(1);
    expect(titles(section(page, "audience"))).toEqual(["Field engineers who work offline."]);
    expect(within(page).queryByTestId("folio-charter-limits")).toBeNull();
    expect(within(page).getByTestId("folio-charter-add-list").dataset.value).toBe("audience");
    expect(within(page).getByTestId("folio-charter-add-text").getAttribute("placeholder")).toBe("The people this project is made for.");

    fireEvent.click(pills[0]);
    expect(within(page).getByTestId("folio-charter-lists").querySelectorAll("section")).toHaveLength(5);
    // "All" leaves the field on the list it was on.
    expect(within(page).getByTestId("folio-charter-add-list").dataset.value).toBe("audience");
    expect(rawKeys()).toEqual([]);
  });
});

describe("a line opens over the list", () => {
  it("with the passage and the file it rests on, and a rewording goes out as one request with the stamp", async () => {
    const page = await openCharter();
    const detail = await openLine(section(page, "limits"), 0);
    expect(within(detail).getByTestId("folio-charter-detail-text").textContent).toContain("No change may need a server of our own.");
    expect(within(detail).getByTestId("folio-charter-detail-meta").textContent).toBe("Hard limits · README.md · drafted 1 minute ago");
    const evidence = within(detail).getByTestId("folio-charter-evidence");
    expect(evidence.textContent).toContain("The passage it rests on");
    expect(evidence.textContent).toContain("It runs without servers of our own.");
    expect(evidence.textContent).toContain("README.md");
    // The list stays under it.
    expect(screen.getByTestId("folio-charter")).toBeTruthy();

    fireEvent.click(within(detail).getByTestId("folio-charter-edit"));
    fireEvent.change(within(detail).getByTestId("folio-charter-edit-text"), { target: { value: "Nothing may  need a server we run." } });
    fireEvent.click(within(detail).getByTestId("folio-charter-save"));
    await waitFor(() =>
      expect(within(screen.getByTestId("folio-charter-detail")).getByTestId("folio-charter-detail-text").textContent).toContain(
        "Nothing may need a server we run.",
      ),
    );
    const [put] = sent("/charter");
    expect(put.method).toBe("PUT");
    expect(put.body!.seen).toBe(100);
    expect((put.body!.sections as Record<string, unknown>).limits).toEqual([
      { id: "l1", text: "Nothing may need a server we run." },
      { id: "l2", text: "Every feature works on three operating systems." },
    ]);
    expect((put.body!.sections as Record<string, unknown>).audience).toEqual([{ id: "a1", text: "Field engineers who work offline." }]);
    const after = screen.getByTestId("folio-charter-detail");
    expect(within(after).getByTestId("folio-charter-detail-meta").textContent).toBe("Hard limits · Your line · written now");
    expect(within(after).getByTestId("folio-charter-evidence").textContent).toContain("The passage it was first drafted from");
    // The reworded line is the newest: it stands first.
    expect(titles(section(page, "limits"))[0]).toBe("Nothing may need a server we run.");
    expect(rawKeys()).toEqual([]);
  });

  it("a removal goes out without the line, and the detail gives way to the list", async () => {
    const page = await openCharter();
    const detail = await openLine(section(page, "limits"), 1);
    fireEvent.click(within(detail).getByTestId("folio-charter-remove"));
    await waitFor(() => expect(screen.queryByTestId("folio-charter-detail")).toBeNull());
    expect((sent("/charter")[0].body!.sections as Record<string, unknown>).limits).toEqual([
      { id: "l1", text: "No change may need a server of our own." },
    ]);
    await waitFor(() => expect(titles(section(page, "limits"))).toEqual(["No change may need a server of our own."]));
  });

  it("says a refusal in words inside the detail, not on the page's head", async () => {
    failing = { "/charter": [409, "charter_changed"] };
    const page = await openCharter();
    const detail = await openLine(section(page, "limits"), 1);
    fireEvent.click(within(detail).getByTestId("folio-charter-remove"));
    const error = await within(detail).findByTestId("folio-charter-line-error");
    expect(error.textContent).toBe("The charter changed since you read it. Look at it once more, then decide.");
    expect(within(page).queryByTestId("folio-charter-action-error")).toBeNull();
    expect(screen.getByTestId("folio-charter-detail")).toBeTruthy();
  });

  it("says a refusal only in the detail of the line it came from, never in another line's", async () => {
    failing = { "/charter": [409, "charter_changed"] };
    const page = await openCharter();
    const removing = await openLine(section(page, "limits"), 1);
    fireEvent.click(within(removing).getByTestId("folio-charter-remove"));
    await within(removing).findByTestId("folio-charter-line-error");
    fireEvent.click(within(removing).getByTestId("folio-charter-detail-back"));
    await waitFor(() => expect(screen.queryByTestId("folio-charter-detail")).toBeNull());

    // Nothing was done to these lines: neither one of another list nor the other line of the same list says it.
    for (const [list, at] of [["audience", 0], ["limits", 0]] as const) {
      const other = await openLine(section(page, list), at);
      expect(within(other).getByTestId("folio-charter-edit")).toBeTruthy();
      expect(within(other).queryByTestId("folio-charter-line-error")).toBeNull();
      fireEvent.click(within(other).getByTestId("folio-charter-detail-back"));
      await waitFor(() => expect(screen.queryByTestId("folio-charter-detail")).toBeNull());
    }
    // Nor the head, nor the field.
    expect(within(page).queryByTestId("folio-charter-action-error")).toBeNull();
    expect(within(page).queryByTestId("folio-charter-add-error")).toBeNull();
  });

  it("keeps a line's refusal with that line when the person leaves the charter and opens it again", async () => {
    failing = { "/charter": [409, "charter_changed"] };
    const page = await openCharter();
    const removing = await openLine(section(page, "limits"), 1);
    expect(removing.dataset.key).toBe("line:l2");
    fireEvent.click(within(removing).getByTestId("folio-charter-remove"));
    await within(removing).findByTestId("folio-charter-line-error");
    await closeLine();
    expect(within(page).queryByTestId("folio-charter-action-error")).toBeNull();

    const again = await leaveAndOpenAgain(page);
    // Nothing was pressed at the head or in the field, so neither says it.
    expect(within(again).queryByTestId("folio-charter-action-error")).toBeNull();
    expect(within(again).queryByTestId("folio-charter-add-error")).toBeNull();
    const other = await openLine(section(again, "limits"), 0);
    expect(other.dataset.key).toBe("line:l1");
    expect(within(other).queryByTestId("folio-charter-line-error")).toBeNull();
    await closeLine();
    // The line it came from still does, until the next action.
    const same = await openLine(section(again, "limits"), 1);
    expect(same.dataset.key).toBe("line:l2");
    expect(within(same).getByTestId("folio-charter-line-error").textContent).toBe(CHANGED);
  });

  it("a line's change still under way is not said at the head when the charter is opened again", async () => {
    let release = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    const answer = backend();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        if (init?.method === "PUT") await held;
        return answer(input, init);
      }),
    );
    const page = await openCharter();
    const removing = await openLine(section(page, "limits"), 1);
    fireEvent.click(within(removing).getByTestId("folio-charter-remove"));
    const draft = () => within(screen.getByTestId("folio-charter")).getByTestId("folio-charter-draft") as HTMLButtonElement;
    await waitFor(() => expect(draft().disabled).toBe(true));
    expect(draft().textContent).toBe("Read the files again");
    await closeLine();

    const again = await leaveAndOpenAgain(page);
    // One change at a time still holds, but the head's own button did not start this one.
    expect(draft().disabled).toBe(true);
    expect(draft().textContent).toBe("Read the files again");
    release();
    await waitFor(() => expect(titles(section(again, "limits"))).toEqual(["No change may need a server of our own."]));
    await waitFor(() => expect(draft().disabled).toBe(false));
    expect(within(again).queryByTestId("folio-charter-action-error")).toBeNull();
  });

  it.each([
    ["went through", undefined],
    ["was refused", [409, "charter_no_model"] as [number, string]],
  ])("says it is working at the head while the head's draft runs, and not while a line's change after it does (the draft %s)", async (_, refusal) => {
    if (refusal) failing = { "/charter/draft": refusal };
    // Every change waits until the test lets it through, one at a time, in the order it was sent.
    const held: (() => void)[] = [];
    const answer = backend();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        if ((init?.method ?? "GET") !== "GET") await new Promise<void>((resolve) => held.push(resolve));
        return answer(input, init);
      }),
    );
    const release = async () => {
      await waitFor(() => expect(held).toHaveLength(1));
      held.shift()!();
    };
    const page = await openCharter();
    const draft = () => within(page).getByTestId("folio-charter-draft") as HTMLButtonElement;

    fireEvent.click(draft());
    await waitFor(() => expect(draft().textContent).toBe("Working on it"));
    expect(draft().disabled).toBe(true);
    await release();
    await waitFor(() => expect(draft().disabled).toBe(false));
    expect(draft().textContent).toBe("Read the files again");
    expect(within(page).queryByTestId("folio-charter-action-error") !== null).toBe(Boolean(refusal));

    const removing = await openLine(section(page, "limits"), 1);
    fireEvent.click(within(removing).getByTestId("folio-charter-remove"));
    await waitFor(() => expect(draft().disabled).toBe(true));
    // One change at a time still holds, but the head's own button did not start this one.
    expect(draft().textContent).toBe("Read the files again");
    expect(within(page).queryByTestId("folio-charter-action-error")).toBeNull();
    await release();
    await waitFor(() => expect(titles(section(page, "limits"))).toEqual(["No change may need a server of our own."]));
    await waitFor(() => expect(draft().disabled).toBe(false));
    expect(draft().textContent).toBe("Read the files again");
  });
});

describe("the field at the top", () => {
  it("adds a line of the person's own with Enter; it stands first and waits for confirmation", async () => {
    const page = await openCharter();
    expect(within(page).getByTestId("folio-charter-add-list").dataset.value).toBe("limits");
    const field = within(page).getByTestId("folio-charter-add-text");
    expect(field.getAttribute("aria-label")).toBe("A line of your own for: Hard limits");
    fireEvent.change(field, { target: { value: "No telemetry." } });
    fireEvent.keyDown(field, { key: "Enter" });
    await waitFor(() => expect(titles(section(page, "limits"))).toHaveLength(3));
    const [put] = sent("/charter");
    expect(put.body!.seen).toBe(100);
    expect((put.body!.sections as Record<string, { id: string; text: string }[]>).limits.at(-1)).toEqual({ id: "", text: "No telemetry." });
    expect((field as HTMLTextAreaElement).value).toBe("");
    expect(within(page).getByTestId("folio-charter-added").textContent).toBe("Added to Hard limits. It waits for your confirmation.");
    const first = rows(section(page, "limits"))[0];
    expect(title(first)).toBe("No telemetry.");
    expect(meta(first)).toBe("Your line · written now");
    expect(first.dataset.by).toBe("person");
    // Once confirmed, nothing waits any more, and the field no longer says it does.
    fireEvent.click(within(page).getByTestId("folio-charter-confirm"));
    await waitFor(() => expect(within(page).getByTestId("folio-charter-facts").dataset.state).toBe("confirmed"));
    expect(within(page).queryByTestId("folio-charter-added")).toBeNull();
  });

  it("sends to the list picked beside the send button", async () => {
    const page = await openCharter();
    fireEvent.click(within(page).getByTestId("folio-charter-add-list"));
    fireEvent.click(await screen.findByRole("option", { name: "Jobs it takes off people" }));
    expect(within(page).getByTestId("folio-charter-add-list").dataset.value).toBe("jobs");
    fireEvent.change(within(page).getByTestId("folio-charter-add-text"), { target: { value: "Sums a column of readings in the field." } });
    fireEvent.click(within(page).getByTestId("folio-charter-add"));
    await waitFor(() => expect(titles(section(page, "jobs"))).toEqual(["Sums a column of readings in the field."]));
    expect((sent("/charter")[0].body!.sections as Record<string, unknown>).jobs).toEqual([
      { id: "", text: "Sums a column of readings in the field." },
    ]);
  });

  it("says when the list is full and sends nothing, so no line is dropped unsaid", async () => {
    charter = charterOf("draft");
    charter.sections.limits = Array.from({ length: 12 }, (_, n) => drafted(`f${n}`, `Limit ${n + 1}.`, "It runs without servers of our own."));
    const page = await openCharter();
    fireEvent.change(within(page).getByTestId("folio-charter-add-text"), { target: { value: "One more." } });
    expect((within(page).getByTestId("folio-charter-add") as HTMLButtonElement).disabled).toBe(true);
    expect(within(page).getByTestId("folio-charter-full").textContent).toBe(
      "Hard limits holds 12 lines, the most one list can hold. Remove one first.",
    );
    fireEvent.keyDown(within(page).getByTestId("folio-charter-add-text"), { key: "Enter" });
    expect(sent("/charter")).toHaveLength(0);
  });

  it("keeps its refusal beside the field when the person leaves the charter and opens it again", async () => {
    failing = { "/charter": [409, "charter_changed"] };
    const page = await openCharter();
    const field = within(page).getByTestId("folio-charter-add-text");
    fireEvent.change(field, { target: { value: "No telemetry." } });
    fireEvent.keyDown(field, { key: "Enter" });
    expect((await within(page).findByTestId("folio-charter-add-error")).textContent).toBe(CHANGED);
    expect(within(page).queryByTestId("folio-charter-action-error")).toBeNull();

    const again = await leaveAndOpenAgain(page);
    expect(within(again).queryByTestId("folio-charter-action-error")).toBeNull();
    expect(within(again).getByTestId("folio-charter-add-error").textContent).toBe(CHANGED);
  });
});

describe("the decision", () => {
  it("is confirmed with the stamp of what was read, and then every line is in force", async () => {
    const page = await openCharter();
    fireEvent.click(within(page).getByTestId("folio-charter-confirm"));
    await waitFor(() => expect(within(page).getByTestId("folio-charter-facts").dataset.state).toBe("confirmed"));
    expect(sent("/charter/confirm").map((c) => c.body)).toEqual([{ seen: 100 }]);
    // What the reading of the files kept is still said once nothing waits, as the page said it before it was a list.
    expect(within(page).getByTestId("folio-charter-facts").textContent).toBe(
      "Harbor Notes · In force · 3 of 4 drafted lines kept · confirmed now",
    );
    expect(within(page).getByTestId("folio-charter-missing").textContent).toBe(
      "Not found in this project: an index of the docs, decision records.",
    );
    expect(within(page).queryByTestId("folio-charter-confirm")).toBeNull();
    expect(within(page).queryByTestId("folio-charter-discard")).toBeNull();
    expect(within(rows(section(page, "limits"))[0]).getByTestId("folio-charter-line-title").textContent).toContain("In force:");
    expect(rawKeys()).toEqual([]);
  });

  it("says a refusal in words beside the buttons", async () => {
    failing = { "/charter/draft": [409, "charter_no_model"], "/charter/confirm": [409, "charter_changed"] };
    const page = await openCharter();
    fireEvent.click(within(page).getByTestId("folio-charter-draft"));
    const error = await within(page).findByTestId("folio-charter-action-error");
    expect(error.textContent).toContain("No subscription or local model is free for this right now");
    fireEvent.click(within(page).getByTestId("folio-charter-confirm"));
    await waitFor(() =>
      expect(within(page).getByTestId("folio-charter-action-error").textContent).toContain("The charter changed since you read it"),
    );
    expect(rawKeys()).toEqual([]);
    // The head's own refusal is still said at the head once the charter is opened again.
    const again = await leaveAndOpenAgain(page);
    expect(within(again).getByTestId("folio-charter-action-error").textContent).toBe(CHANGED);
    expect(within(again).queryByTestId("folio-charter-add-error")).toBeNull();
  });
});

describe("the other states", () => {
  it("a project without a charter offers a draft and the field for the person's own lines", async () => {
    charter = charterOf("none");
    const page = await openCharter();
    expect(within(page).getByTestId("folio-charter-facts").textContent).toBe("Harbor Notes · No charter yet");
    expect(within(page).queryByTestId("folio-charter-confirm")).toBeNull();
    expect(within(page).queryByTestId("folio-charter-missing")).toBeNull();
    expect(within(page).getAllByTestId("folio-charter-empty")).toHaveLength(5);
    expect(within(page).getByTestId("folio-charter-add-text")).toBeTruthy();
    fireEvent.click(within(page).getByTestId("folio-charter-draft"));
    await waitFor(() => expect(within(page).getByTestId("folio-charter-facts").dataset.state).toBe("draft"));
    expect(sent("/charter/draft")).toHaveLength(1);
    expect(rawKeys()).toEqual([]);
  });

  it("a discarded draft leaves no charter, and the head still says what the reading of the files kept and did not find", async () => {
    const page = await openCharter();
    fireEvent.click(within(page).getByTestId("folio-charter-discard"));
    await waitFor(() => expect(within(page).getByTestId("folio-charter-facts").dataset.state).toBe("none"));
    expect(sent("/charter/discard").map((c) => c.body)).toEqual([{ seen: 100 }]);
    expect(within(page).getByTestId("folio-charter-facts").textContent).toBe("Harbor Notes · No charter yet · 3 of 4 drafted lines kept");
    expect(within(page).getByTestId("folio-charter-missing").textContent).toBe(
      "Not found in this project: an index of the docs, decision records.",
    );
    expect(within(page).getAllByTestId("folio-charter-empty")).toHaveLength(5);
    expect(rawKeys()).toEqual([]);
  });

  it("a confirmed charter read fresh counts what its last draft kept", async () => {
    charter = charterOf("confirmed");
    const page = await openCharter();
    expect(within(page).getByTestId("folio-charter-facts").textContent).toBe(
      "Harbor Notes · In force · 3 of 4 drafted lines kept · confirmed 1 hour ago",
    );
  });

  it("a draft for a project without a README is short, says what was not found and cannot be confirmed empty", async () => {
    const empty = charterOf("none");
    charter = { ...empty, state: "draft", drafted_ms: start, changed_ms: start, missing: ["readme", "docs_index", "decisions", "instructions"] };
    const page = await openCharter();
    expect(within(page).getByTestId("folio-charter-missing").textContent).toBe(
      "Not found in this project: a README, an index of the docs, decision records, instruction files for coding agents.",
    );
    // Nothing was drafted, so there is nothing to count.
    expect(within(page).getByTestId("folio-charter-facts").textContent).not.toContain("drafted lines kept");
    expect(within(page).queryAllByTestId("folio-charter-line")).toHaveLength(0);
    expect((within(page).getByTestId("folio-charter-confirm") as HTMLButtonElement).disabled).toBe(true);
    expect(rawKeys()).toEqual([]);
  });

  it("an amendment shows what would be new and what would go, and that the confirmed charter still stands", async () => {
    const base = charterOf("amendment");
    const now = start;
    charter = {
      ...base,
      // The amendment came from a draft: it was made when the files were read.
      drafted_ms: now - 2 * MINUTE,
      changed_ms: now - 2 * MINUTE,
      sections: {
        ...base.sections,
        limits: [
          drafted("l1", "No change may need a server of our own.", "It runs without servers of our own.", now - 3 * 86_400_000),
          { ...drafted("l3", "No account is needed.", "It needs no account.", now - 2 * MINUTE), change: "new" },
        ],
      },
      removed: { ...base.removed, limits: [drafted("l2", "Every feature works on three operating systems.", "It works on Windows, macOS and Linux.", now - 3 * 86_400_000)] },
    };
    const page = await openCharter();
    expect(within(page).getByTestId("folio-charter-facts").textContent).toBe(
      "Harbor Notes · Changes wait for you · the confirmed charter stays in force until then · 3 of 4 drafted lines kept · drafted 2 minutes ago",
    );
    const limits = section(page, "limits");
    expect(rows(limits).map((row) => [title(row), meta(row), row.dataset.change])).toEqual([
      ["No account is needed.", "New · README.md · drafted 2 minutes ago", "new"],
      ["Every feature works on three operating systems.", "Would be removed · README.md · 2 minutes ago", "removed"],
      ["No change may need a server of our own.", "README.md · drafted 3 days ago", ""],
    ]);
    // A line that would go is read, not edited: confirming or discarding decides it.
    const detail = await openLine(limits, 1);
    expect(within(detail).queryByTestId("folio-charter-edit")).toBeNull();
    expect(within(detail).queryByTestId("folio-charter-remove")).toBeNull();
    fireEvent.click(within(detail).getByTestId("folio-charter-detail-back"));
    await waitFor(() => expect(screen.queryByTestId("folio-charter-detail")).toBeNull());

    expect(within(page).getByTestId("folio-charter-confirm").textContent).toBe("Confirm the changes");
    fireEvent.click(within(page).getByTestId("folio-charter-discard"));
    await waitFor(() => expect(within(page).getByTestId("folio-charter-facts").dataset.state).toBe("confirmed"));
    expect(sent("/charter/discard").map((c) => c.body)).toEqual([{ seen: 100 }]);
    expect(rawKeys()).toEqual([]);
  });

  it("a backend without the route leaves the link in place and says so on the page", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) =>
        String(input) === "/api/folio"
          ? new Response(JSON.stringify(workingOverview()))
          : new Response(JSON.stringify({ detail: "Not found" }), { status: 404 }),
      ),
    );
    renderView();
    fireEvent.click(await screen.findByTestId("folio-charter-open"));
    const error = await screen.findByTestId("folio-charter-error");
    expect(error.textContent).toContain("The charter could not be read. Not found");
    expect(rawKeys()).toEqual([]);
  });
});

describe("every language", () => {
  it.each(["de", "es", "pt", "zh"])("%s: the list page holds no key that did not resolve", async (lang) => {
    setUiLanguage(lang as "de");
    await loadLocaleChunk("folio");
    try {
      const page = await openCharter();
      await openLine(section(page, "limits"), 0);
      fireEvent.click(within(page).getByTestId("folio-charter-add-list"));
      await screen.findByTestId("folio-charter-add-list-panel");
      expect(rawKeys()).toEqual([]);
      expect(within(page).getByTestId("folio-charter-facts").textContent).not.toContain("nothing in force");
    } finally {
      setUiLanguage("en");
    }
  });
});
