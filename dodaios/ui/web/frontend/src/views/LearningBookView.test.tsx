/**
 * The learning book: a row is an icon, a title and one line of facts; its
 * detail shows every loop's entry in the same four parts and opens the loop's
 * own page; the line under the title says what is new since the last look; the
 * loops' states and buttons sit in the menu beside the title; "Take back" and
 * "Lock" call the loop's own routes and nothing is announced; the two tracks
 * are never mixed; a loop that could not be read is named and the rest shows.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { LearningBookView } from "@/views/LearningBookView";
import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import { joinPages, type BookEntry, type LearningBook, type LoopHead, type TrackPage } from "@/lib/learningBookApi";
import { useEventStore } from "@/store/events";
import { useSelfBuildFocus } from "@/store/selfBuildFocus";

const NOW = Date.now();
const DAY = 86_400_000;
const LAST_LOOK_KEY = "dodaios.learning_book.last_look_ms";

function entry(overrides: Partial<BookEntry> & Pick<BookEntry, "id" | "loop" | "track">): BookEntry {
  return {
    kind: "memory",
    what: "",
    source: { loop: overrides.loop, section: "folio", ref: overrides.id, evidence: "", count: null },
    expected: null,
    observed: { measured: false },
    at_ms: NOW - DAY,
    state: "in_effect",
    ended_ms: null,
    ended_by: "",
    actions: { take_back: null, lock: null },
    facts: {},
    ...overrides,
  };
}

const MEMORY = entry({
  id: "memory:a1",
  loop: "memory",
  track: "learned",
  what: "Prefers answers without a summary at the end.",
  source: { loop: "memory", section: "agent-instructions", ref: "a1", evidence: "stop summarising everything", count: null },
  expected: { kind: "remembered", target: "user" },
  at_ms: NOW - 2 * 3_600_000,
});

const CHECK = entry({
  id: "folio:check:k1",
  loop: "folio",
  track: "learned",
  kind: "check",
  what: "pytest tests/db",
  expected: { kind: "check", trigger: "db/" },
  observed: { measured: true, kind: "runs", passes: 7, runs: 9 },
  at_ms: NOW - 3 * DAY,
  facts: { project: "p1", project_name: "atlas" },
});

const LESSON = entry({
  id: "folio:lesson:7",
  loop: "folio",
  track: "learned",
  kind: "lesson",
  what: "Run the migration test before a schema change.",
  expected: { kind: "recalled" },
  at_ms: NOW - 9 * DAY,
  state: "archived",
  facts: { project: "p1", project_name: "atlas" },
});

const BUILD = entry({
  id: "self_build:b1",
  loop: "self_build",
  track: "changed",
  kind: "skill",
  what: "A weekly report from the sales sheet",
  source: { loop: "self_build", section: "self-build", ref: "b1", evidence: "", count: 3 },
  expected: { kind: "case", text: "Asked for 4 times on 3 days." },
  observed: { measured: true, kind: "uses", uses: 4, outcomes: { accepted: 3, corrected: 1 } },
  state: "on_trial",
  at_ms: NOW - 4 * DAY,
  actions: { take_back: { method: "POST", path: "/api/self-build/b1/undo", body: null }, lock: null },
});

const ADMITTED = { step: "admit", verdict: "accept", split: "select", reason: "better", domain: "recall", diff: 0.119, low: 0.02, high: 0.21, n: 84, cost_diff: 0, ts_ms: NOW };

const SETTING = entry({
  id: "self_improvement:c1",
  loop: "self_improvement",
  track: "changed",
  kind: "parameter",
  what: "How well a memory must match before it is shown.",
  source: { loop: "self_improvement", section: "self-improvement", ref: "c1", evidence: "better on 84 tasks", count: 84 },
  expected: { kind: "admitted", verdict: "accept", n: 84, diff: 0.119, low: 0.02, high: 0.21 },
  observed: { measured: true, kind: "check", verdict: "accept", n: 50 },
  at_ms: NOW - 6 * DAY,
  actions: {
    take_back: { method: "POST", path: "/api/self-improvement/changes/c1/undo", body: null },
    lock: { method: "POST", path: "/api/self-improvement/locks", body: { surface: "parameter", target: "recall.min_score" }, locked: false },
  },
  facts: {
    state: "live",
    change: { id: "c1", surface: "parameter", target: "recall.min_score", state: "live", before: null, after: 4, default: 0, doc: "", admitted: ADMITTED },
  },
});

/**
 * A how-to the assistant wrote for itself: the memory's note, under Learned, with
 * the Undo and the track the self-change registry keeps for it (loops.py, `lends`).
 */
const NOTE = entry({
  id: "memory:m1",
  loop: "memory",
  track: "learned",
  kind: "note",
  what: "Quote paths with spaces for the shell tool.",
  source: { loop: "memory", section: "agent-instructions", ref: "m1", evidence: "", count: null },
  expected: { kind: "remembered", target: "memory" },
  observed: { measured: true, kind: "track", shown: 3, shown_through: null, min_requests: 5 },
  at_ms: NOW - 8 * DAY,
  actions: { take_back: { method: "POST", path: "/api/self-improvement/changes/c2/undo", body: null }, lock: null },
  facts: { target: "memory", via: "", store: "vault", note: "how_to" },
});

function head(loop: string, section: string, overrides: Partial<LoopHead> = {}): LoopHead {
  return { loop, section, readable: true, state: "running", reason: "", control: null, entries: 1, ...overrides };
}

const pause = (path: string, paused: boolean) => ({ method: "POST", path, body: { paused } });
/** The memory's own switch: the Memory page's "Pause learning" (dodaios/learning_book/loops.py). */
const MEMORY_PAUSE = { method: "PUT", path: "/api/memory/vault/pause", body: { forever: true } };

function book(overrides: Partial<LearningBook> = {}): LearningBook {
  return {
    now_ms: NOW,
    page_size: 20,
    loops: [
      head("memory", "agent-instructions", { control: MEMORY_PAUSE }),
      head("folio", "folio", { state: "paused", control: pause("/api/folio/pause", false) }),
      head("self_build", "self-build", { control: pause("/api/self-build/pause", true) }),
      head("self_improvement", "self-improvement", { control: pause("/api/self-improvement/pause", true) }),
    ],
    unreadable: [],
    since: null,
    learned: { entries: [MEMORY, CHECK, NOTE, LESSON], total: 4, next_before_ms: null },
    changed: { entries: [BUILD, SETTING], total: 2, next_before_ms: null },
    ...overrides,
  };
}

interface Call {
  url: string;
  method: string;
  body: unknown;
}

function installFetch(first: LearningBook, more: { older?: LearningBook; fail?: string } = {}) {
  const calls: Call[] = [];
  let current = first;
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    const answer = (payload: unknown, status = 200) =>
      ({ ok: status < 400, status, json: async () => payload, text: async () => JSON.stringify(payload) }) as Response;
    if (method === "GET" && url.startsWith("/api/learning-book")) {
      const params = new URL(url, "http://book").searchParams;
      const base = params.has("before_ms") && more.older ? more.older : current;
      // What the backend does with `loop` and `track` (dodaios/learning_book/book.py).
      const loop = params.get("loop");
      const track = params.get("track");
      const narrow = (name: "learned" | "changed", page: TrackPage | null): TrackPage | null => {
        if (!page || (track && track !== name)) return null;
        if (!loop) return page;
        const entries = page.entries.filter((row) => row.loop === loop);
        return { entries, total: entries.length, next_before_ms: page.next_before_ms };
      };
      return answer({ ...base, learned: narrow("learned", base.learned), changed: narrow("changed", base.changed) });
    }
    if (more.fail) return answer({ detail: more.fail }, 409);
    const undo = /\/(?:changes\/)?([^/]+)\/undo$/.exec(url);
    if (method === "POST" && undo) {
      // What the loop would keep: the entry is taken back and offers nothing more.
      const taken = (row: BookEntry): BookEntry =>
        row.actions.take_back?.path === url ? { ...row, state: "taken_back", actions: { take_back: null, lock: null } } : row;
      current = {
        ...current,
        learned: { ...current.learned!, entries: current.learned!.entries.map(taken) },
        changed: { ...current.changed!, entries: current.changed!.entries.map(taken) },
      };
      return answer({ ok: true });
    }
    if (method === "POST" && url.endsWith("/locks")) {
      const locked = (row: BookEntry): BookEntry =>
        row.actions.lock ? { ...row, state: "locked", actions: { ...row.actions, lock: { ...row.actions.lock, path: `${url}/remove`, locked: true } } } : row;
      current = { ...current, changed: { ...current.changed!, entries: current.changed!.entries.map(locked) } };
      return answer({ ok: true, locked: true });
    }
    if ((method === "POST" || method === "PUT") && url.endsWith("/pause")) return answer({ ok: true });
    return answer({ detail: "not found" }, 404);
  });
  vi.stubGlobal("fetch", mock);
  return calls;
}

function show(client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  render(
    <QueryClientProvider client={client}>
      <LearningBookView />
    </QueryClientProvider>,
  );
  return client;
}

/** What the WebSocket does when a loop says it changed (hooks/useWebSocket.ts). */
async function loopsChanged(client: QueryClient): Promise<void> {
  await act(async () => {
    await client.invalidateQueries({ queryKey: ["learning-book"] });
  });
}

async function rows(): Promise<HTMLElement[]> {
  await screen.findAllByTestId("lb-track");
  return screen.queryAllByTestId("lb-entry");
}

function row(id: string): HTMLElement {
  const found = screen.getAllByTestId("lb-entry").find((el) => el.getAttribute("data-entry-id") === id);
  if (!found) throw new Error(`no entry ${id}`);
  return found;
}

function section(track: "learned" | "changed"): HTMLElement {
  const found = screen.getAllByTestId("lb-track").find((el) => el.getAttribute("data-track") === track);
  if (!found) throw new Error(`no section ${track}`);
  return found;
}

function ids(track: "learned" | "changed"): (string | null)[] {
  return within(section(track)).queryAllByTestId("lb-entry").map((el) => el.getAttribute("data-entry-id"));
}

/** Open an entry's detail over the list. */
async function openDetail(id: string) {
  fireEvent.click(within(row(id)).getByTestId("lb-row"));
  return within(await screen.findByTestId("lb-detail"));
}

async function closeDetail(): Promise<void> {
  fireEvent.click(screen.getByTestId("lb-back"));
  await waitFor(() => expect(screen.queryByTestId("lb-detail")).toBeNull());
}

function pick(loop: string): void {
  const pill = screen.getAllByTestId("lb-pill").find((el) => el.getAttribute("data-loop") === loop);
  fireEvent.click(pill!);
}

/** No key of a catalog may reach the screen: a missing string shows as its key. */
function expectNoRawKeys(): void {
  expect(document.body.textContent ?? "").not.toMatch(/learning_book\.|self_improvement\.|nav\.\w/);
}

beforeEach(async () => {
  window.localStorage.clear();
  setUiLanguage("en");
  await loadLocaleChunk("learning_book");
  await loadLocaleChunk("self_improvement");
  useEventStore.setState({ activeSection: "learning-book", toasts: [] });
  useSelfBuildFocus.setState({ buildId: null });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("LearningBookView", () => {
  it("shows a row as an icon, a title and one line of facts, with no button of its own", async () => {
    installFetch(book());
    show();
    await rows();
    const build = within(row(BUILD.id));
    expect(build.getByTestId("lb-what").textContent).toBe("A weekly report from the sales sheet");
    expect(build.getByTestId("lb-meta").textContent).toBe("Built for you · Skill · On trial · 4 days ago");
    // A learned setting is called what the Self-improvement page calls it.
    expect(within(row(SETTING.id)).getByTestId("lb-what").textContent).toBe("Minimum match for a memory: 0 → 4");
    expect(within(row(LESSON.id)).getByTestId("lb-meta").textContent).toBe("Ideas & Implementation · Lesson · Archived · 9 days ago");
    // The row is the one control; "Take back" and the four parts live in the detail.
    for (const el of await rows()) expect(within(el).getAllByRole("button").length).toBe(1);
    expect(screen.queryByTestId("lb-take-back")).toBeNull();
    expect(screen.queryByTestId("lb-expected")).toBeNull();
    expectNoRawKeys();
  });

  it("shows an entry of each loop in the same four parts in its detail", async () => {
    installFetch(book());
    show();
    await rows();

    let detail = await openDetail(MEMORY.id);
    expect(detail.getByTestId("lb-detail-what").textContent).toBe("Prefers answers without a summary at the end.");
    expect(detail.getByTestId("lb-detail-meta").textContent).toBe("Memory and notes · Memory · In effect · 2 hours ago");
    expect(detail.getByTestId("lb-from").textContent).toBe("Memory and notes · you said: “stop summarising everything”");
    expect(detail.getByTestId("lb-expected").textContent).toBe("To be at hand in later conversations.");
    expect(detail.getByTestId("lb-seen").textContent).toBe("Not measured.");
    // What was learned on the fast clock has no button.
    expect(detail.queryByTestId("lb-take-back")).toBeNull();
    await closeDetail();

    detail = await openDetail(CHECK.id);
    expect(detail.getByTestId("lb-from").textContent).toBe("Ideas & Implementation · project atlas");
    expect(detail.getByTestId("lb-expected").textContent).toBe("To run after a change under db/.");
    expect(detail.getByTestId("lb-seen").textContent).toBe("Runs passed: 7 of 9.");
    await closeDetail();

    detail = await openDetail(BUILD.id);
    expect(detail.getByTestId("lb-from").textContent).toBe("Built for you · from 3 of your requests");
    expect(detail.getByTestId("lb-expected").textContent).toBe("Asked for 4 times on 3 days.");
    expect(detail.getByTestId("lb-seen").textContent).toBe("Uses so far: 4. Accepted 3 of 4, corrected 1, ignored 0.");
    await closeDetail();

    detail = await openDetail(SETTING.id);
    expect(detail.getByTestId("lb-from").textContent).toBe("Self-improvement · measured on 84 tasks");
    expect(detail.getByTestId("lb-expected").textContent).toBe("To keep what let it in: better than without it, measured on 84 tasks.");
    expect(detail.getByTestId("lb-seen").textContent).toBe("Held again on 50 other tasks.");
    await closeDetail();

    // A how-to the assistant wrote for itself is the memory's note; too few requests to say
    // how it did: the page says so instead of a share. Self-improvement's Undo is its "Take back".
    detail = await openDetail(NOTE.id);
    expect(detail.getByTestId("lb-detail-meta").textContent).toBe("Memory and notes · Note · In effect · 8 days ago");
    expect(detail.getByTestId("lb-from").textContent).toBe("Memory and notes · written after a tool failed and a later call worked");
    expect(detail.getByTestId("lb-expected").textContent).toBe("To be at hand in later conversations.");
    expect(detail.getByTestId("lb-seen").textContent).toBe("Shown in 3 of your requests. Too few to say how they went (fewer than 5).");
    expect(detail.getByTestId("lb-take-back")).toBeTruthy();
    expectNoRawKeys();
  });

  it("says a note from SOUL.md rests on the person's words; only a how-to on a tool that failed", async () => {
    // The memory's notebooks call SOUL.md's entries notes too (loops.py): kind alone does not make a how-to.
    const soul = entry({
      id: "memory:s1",
      loop: "memory",
      track: "learned",
      kind: "note",
      what: "Keeps its answers short.",
      source: { loop: "memory", section: "agent-instructions", ref: "s1", evidence: "keep it short", count: null },
      expected: { kind: "remembered", target: "soul" },
      facts: { target: "soul", via: "", store: "notebook" },
    });
    installFetch(book({ learned: { entries: [MEMORY, soul, NOTE], total: 3, next_before_ms: null } }));
    show();
    await rows();
    let detail = await openDetail(soul.id);
    expect(detail.getByTestId("lb-detail-meta").textContent).toBe("Memory and notes · Note · In effect · yesterday");
    expect(detail.getByTestId("lb-from").textContent).toBe("Memory and notes · you said: “keep it short”");
    await closeDetail();
    detail = await openDetail(NOTE.id);
    expect(detail.getByTestId("lb-from").textContent).toBe("Memory and notes · written after a tool failed and a later call worked");
  });

  it("keeps the two tracks apart, Changed first, each newest first", async () => {
    installFetch(
      book({
        learned: { entries: [NOTE, LESSON, MEMORY, CHECK], total: 4, next_before_ms: null },
        changed: { entries: [SETTING, BUILD], total: 2, next_before_ms: null },
      }),
    );
    show();
    await rows();
    expect(screen.getAllByTestId("lb-track").map((el) => el.getAttribute("data-track"))).toEqual(["changed", "learned"]);
    expect(ids("changed")).toEqual([BUILD.id, SETTING.id]);
    expect(ids("learned")).toEqual([MEMORY.id, CHECK.id, NOTE.id, LESSON.id]);
    expect(within(section("changed")).getByRole("heading").textContent).toBe("Changed");
    expect(within(section("learned")).getByRole("heading").textContent).toBe("Learned");
  });

  it("filters both sections by the place it learned in, one pill at a time", async () => {
    installFetch(book());
    show();
    await rows();
    expect(screen.getAllByTestId("lb-pill").map((el) => el.textContent)).toEqual([
      "All", "Memory", "Built for you", "Self-improvement", "Ideas & Implementation",
    ]);
    pick("folio");
    await waitFor(() => expect(ids("learned")).toEqual([CHECK.id, LESSON.id]));
    await waitFor(() => expect(within(section("changed")).getByTestId("lb-empty").textContent).toBe("Nothing here from Ideas & Implementation."));
    expect(ids("changed")).toEqual([]);
    expect(screen.getAllByTestId("lb-pill").filter((el) => el.getAttribute("aria-pressed") === "true").length).toBe(1);
    pick("self_improvement");
    await waitFor(() => expect(ids("changed")).toEqual([SETTING.id]));
    pick("memory");
    await waitFor(() => expect(ids("learned")).toEqual([MEMORY.id, NOTE.id]));
    pick("all");
    expect(ids("changed").length).toBe(2);
  });

  it("shows six rows of a section and the rest on \"View all\"", async () => {
    const many = Array.from({ length: 8 }, (_, i) => entry({ id: `memory:m${i}`, loop: "memory", track: "learned", what: `m${i}`, at_ms: NOW - (i + 1) * DAY }));
    installFetch(book({ learned: { entries: many, total: 8, next_before_ms: null } }));
    show();
    await rows();
    expect(ids("learned").length).toBe(6);
    // Two changes fit: nothing more to view.
    expect(within(section("changed")).queryByTestId("lb-view-all")).toBeNull();
    fireEvent.click(within(section("learned")).getByTestId("lb-view-all"));
    expect(ids("learned").length).toBe(8);
    fireEvent.click(within(section("learned")).getByTestId("lb-view-all"));
    expect(ids("learned").length).toBe(6);
  });

  it("offers \"View all\" on exactly six rows only when earlier ones exist", async () => {
    const six = Array.from({ length: 6 }, (_, i) => entry({ id: `memory:m${i}`, loop: "memory", track: "learned", what: `m${i}`, at_ms: NOW - (i + 1) * DAY }));
    installFetch(book({ learned: { entries: six, total: 6, next_before_ms: null } }));
    show();
    await rows();
    expect(ids("learned").length).toBe(6);
    expect(within(section("learned")).queryByTestId("lb-view-all")).toBeNull();
    cleanup();
    installFetch(book({ learned: { entries: six, total: 7, next_before_ms: NOW - 6 * DAY } }));
    show();
    await rows();
    expect(ids("learned").length).toBe(6);
    expect(within(section("learned")).getByTestId("lb-view-all")).toBeTruthy();
  });

  it("opens each entry in its loop's own page from its detail", async () => {
    installFetch(book());
    show();
    await rows();
    fireEvent.click((await openDetail(MEMORY.id)).getByTestId("lb-open"));
    expect(useEventStore.getState().activeSection).toBe("agent-instructions");
    await waitFor(() => expect(screen.queryByTestId("lb-detail")).toBeNull());
    fireEvent.click((await openDetail(CHECK.id)).getByTestId("lb-open"));
    expect(useEventStore.getState().activeSection).toBe("folio");
    await waitFor(() => expect(screen.queryByTestId("lb-detail")).toBeNull());
    fireEvent.click((await openDetail(SETTING.id)).getByTestId("lb-open"));
    expect(useEventStore.getState().activeSection).toBe("self-improvement");
    await waitFor(() => expect(screen.queryByTestId("lb-detail")).toBeNull());
    // A build opens as its own case file in "Built for you".
    fireEvent.click((await openDetail(BUILD.id)).getByTestId("lb-open"));
    expect(useEventStore.getState().activeSection).toBe("self-build");
    expect(useSelfBuildFocus.getState().buildId).toBe("b1");
  });

  it("says in one line what is new since the last look, and remembers this look", async () => {
    const calls = installFetch(book());
    show();
    expect((await screen.findByTestId("lb-since")).textContent).toBe("So far: 4 learned, 2 changed");
    expect(calls[0].url).toBe("/api/learning-book");
    expect(screen.queryByTestId("lb-new")).toBeNull();
    expect(Number(window.localStorage.getItem(LAST_LOOK_KEY))).toBeGreaterThanOrEqual(NOW);
    // A paused loop is said in a few words on the same line.
    expect(screen.getByTestId("lb-held").textContent).toBe(" · Ideas & Implementation paused");
    cleanup();

    const last = NOW - DAY;
    window.localStorage.setItem(LAST_LOOK_KEY, String(last));
    const again = installFetch(book({ since: { since_ms: last, learned: 1, changed: 0 } }));
    show();
    expect((await screen.findByTestId("lb-since")).textContent).toBe("Since yesterday: 1 learned, 0 changed");
    expect(again[0].url).toBe(`/api/learning-book?since_ms=${last}`);
    // Only what is newer than the last look carries the mark.
    expect(within(row(MEMORY.id)).getByTestId("lb-new").textContent).toBe("New since your last look");
    expect(within(row(CHECK.id)).queryByTestId("lb-new")).toBeNull();
    cleanup();

    window.localStorage.setItem(LAST_LOOK_KEY, String(last));
    installFetch(book({ since: { since_ms: last, learned: 0, changed: 0 } }));
    show();
    expect((await screen.findByTestId("lb-since")).textContent).toBe("Nothing new since yesterday");
  });

  it("keeps each loop's state and its own button in the menu beside the title", async () => {
    const calls = installFetch(book());
    const client = show();
    await rows();
    expect(screen.queryByTestId("lb-loops")).toBeNull();
    fireEvent.click(screen.getByTestId("lb-loops-toggle"));
    const loops = screen.getAllByTestId("lb-loop");
    expect(loops.map((el) => [el.getAttribute("data-loop"), within(el).getByTestId("lb-loop-state").textContent])).toEqual([
      ["memory", "Running"],
      ["folio", "Paused"],
      ["self_build", "Running"],
      ["self_improvement", "Running"],
    ]);
    // Each loop's own word; the memory's is the Memory page's "Pause learning".
    expect(within(loops[0]).getByTestId("lb-loop-control").textContent).toBe("Pause");
    expect(within(loops[1]).getByTestId("lb-loop-control").textContent).toBe("Resume");
    expect(within(loops[2]).getByTestId("lb-loop-control").textContent).toBe("Pause");
    expect(within(loops[3]).getByTestId("lb-loop-control").textContent).toBe("Stop");

    fireEvent.click(within(loops[3]).getByTestId("lb-loop-control"));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")).toEqual({ url: "/api/self-improvement/pause", method: "POST", body: { paused: true } });

    // The memory's button is that page's own route, and that page reads its switch again.
    client.setQueryData(["memory-vault", "pause"], { paused: false, until: null });
    await waitFor(() => expect((within(loops[0]).getByTestId("lb-loop-control") as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(within(screen.getAllByTestId("lb-loop")[0]).getByTestId("lb-loop-control"));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(calls.find((c) => c.method === "PUT")).toEqual({ url: "/api/memory/vault/pause", method: "PUT", body: { forever: true } });
    await waitFor(() => expect(client.getQueryState(["memory-vault", "pause"])?.isInvalidated).toBe(true));

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("lb-loops")).toBeNull();
    fireEvent.click(screen.getByTestId("lb-loops-toggle"));
    fireEvent.click(within(screen.getAllByTestId("lb-loop")[1]).getByTestId("lb-loop-open"));
    expect(useEventStore.getState().activeSection).toBe("folio");
  });

  it("says a loop that has not started yet in the menu, not on the line", async () => {
    installFetch(
      book({
        loops: [
          head("memory", "agent-instructions"),
          head("folio", "folio", { state: "stopped", reason: "first_visit" }),
          head("self_build", "self-build"),
          head("self_improvement", "self-improvement"),
        ],
      }),
    );
    show();
    await rows();
    expect(screen.queryByTestId("lb-held")).toBeNull();
    fireEvent.click(screen.getByTestId("lb-loops-toggle"));
    expect(within(screen.getAllByTestId("lb-loop")[1]).getByTestId("lb-loop-state").textContent).toBe("Not started yet");
  });

  it("takes a change back through the loop's own route and announces nothing", async () => {
    const calls = installFetch(book());
    show();
    await rows();

    let detail = await openDetail(BUILD.id);
    fireEvent.click(detail.getByTestId("lb-take-back"));
    await waitFor(() => expect(row(BUILD.id).getAttribute("data-state")).toBe("taken_back"));
    expect(calls.find((c) => c.method === "POST")).toEqual({ url: "/api/self-build/b1/undo", method: "POST", body: {} });
    // The detail follows the loop: taken back, and nothing more to take back.
    await waitFor(() => expect(screen.getByTestId("lb-detail").getAttribute("data-state-of-entry")).toBe("taken_back"));
    expect(detail.queryByTestId("lb-take-back")).toBeNull();
    expect(within(row(BUILD.id)).getByTestId("lb-meta").textContent).toMatch(/· Taken back ·/);
    await closeDetail();

    detail = await openDetail(SETTING.id);
    fireEvent.click(detail.getByTestId("lb-take-back"));
    await waitFor(() => expect(row(SETTING.id).getAttribute("data-state")).toBe("taken_back"));
    expect(calls.filter((c) => c.method === "POST")[1].url).toBe("/api/self-improvement/changes/c1/undo");
    // No toast after an action (dodaios/ui/web/frontend/AGENTS.md).
    expect(useEventStore.getState().toasts).toEqual([]);
  });

  it("locks a setting through the loop's own route; a note has no lock", async () => {
    const calls = installFetch(book());
    show();
    await rows();
    expect((await openDetail(NOTE.id)).queryByTestId("lb-lock")).toBeNull();
    await closeDetail();
    expect((await openDetail(BUILD.id)).queryByTestId("lb-lock")).toBeNull();
    await closeDetail();

    const detail = await openDetail(SETTING.id);
    fireEvent.click(detail.getByTestId("lb-lock"));
    await waitFor(() => expect(row(SETTING.id).getAttribute("data-state")).toBe("locked"));
    expect(calls.find((c) => c.method === "POST")).toEqual({
      url: "/api/self-improvement/locks",
      method: "POST",
      body: { surface: "parameter", target: "recall.min_score" },
    });
    await waitFor(() => expect(detail.getByTestId("lb-lock").textContent).toBe("Unlock"));
    expect(within(row(SETTING.id)).getByTestId("lb-meta").textContent).toMatch(/· Locked ·/);
  });

  it("says in the detail when a loop refuses", async () => {
    installFetch(book(), { fail: "a reverted change is not in effect" });
    show();
    await rows();
    const detail = await openDetail(SETTING.id);
    fireEvent.click(detail.getByTestId("lb-take-back"));
    expect((await screen.findByTestId("lb-action-error")).textContent).toBe("That did not work: a reverted change is not in effect");
    expect(useEventStore.getState().toasts).toEqual([]);
  });

  it("names a loop that could not be read and still shows the rest", async () => {
    installFetch(
      book({
        loops: [
          head("memory", "agent-instructions"),
          head("folio", "folio", { readable: false, state: "unreadable", entries: 0 }),
          head("self_build", "self-build"),
          head("self_improvement", "self-improvement"),
        ],
        unreadable: ["folio"],
        learned: { entries: [MEMORY], total: 1, next_before_ms: null },
      }),
    );
    show();
    expect((await screen.findByTestId("lb-unreadable")).textContent).toBe(" · Ideas & Implementation could not be read");
    expect(ids("learned")).toEqual([MEMORY.id]);
    fireEvent.click(screen.getByTestId("lb-loops-toggle"));
    expect(within(screen.getAllByTestId("lb-loop")[1]).getByTestId("lb-loop-state").textContent).toBe("Could not be read");
    expectNoRawKeys();
  });

  it("works with every loop switched off", async () => {
    const off = ["memory", "folio", "self_build", "self_improvement"];
    installFetch(
      book({
        loops: off.map((loop) => head(loop, "folio", { readable: false, state: "unreadable", entries: 0 })),
        unreadable: off,
        learned: { entries: [], total: 0, next_before_ms: null },
        changed: { entries: [], total: 0, next_before_ms: null },
      }),
    );
    show();
    await screen.findAllByTestId("lb-track");
    expect(screen.getAllByTestId("lb-empty").map((el) => el.textContent)).toEqual(["Nothing changed yet.", "Nothing learned yet."]);
    expect(screen.getByTestId("lb-since").textContent).toBe("So far: 0 learned, 0 changed");
    expect(screen.getByTestId("lb-unreadable").textContent).toBe(" · 4 of 4 places could not be read");
    expectNoRawKeys();
  });

  it("pages a track back in time on request", async () => {
    const before = NOW - 9 * DAY;
    const older = book({ learned: { entries: [LESSON], total: 3, next_before_ms: null }, changed: null });
    const calls = installFetch(book({ learned: { entries: [MEMORY, CHECK], total: 3, next_before_ms: before } }), { older });
    show();
    await rows();
    expect(ids("learned").length).toBe(2);
    // Earlier entries are asked for only once the section is opened in full.
    expect(screen.queryByTestId("lb-earlier")).toBeNull();
    fireEvent.click(within(section("learned")).getByTestId("lb-view-all"));
    // Opened in full, the section reads its newest page again before it pages further.
    await waitFor(() => expect((screen.getByTestId("lb-earlier") as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByTestId("lb-earlier"));
    await waitFor(() => expect(ids("learned")).toEqual([MEMORY.id, CHECK.id, LESSON.id]));
    expect(calls[calls.length - 1].url).toBe(`/api/learning-book?before_ms=${before}&track=learned`);
    expect(screen.queryByTestId("lb-earlier")).toBeNull();
    // One list: the earlier entries join the rows that were there.
    expect(within(section("learned")).getAllByRole("list").length).toBe(1);
  });

  it("survives an answer from another version of the backend", async () => {
    const odd = { loops: [{ loop: "memory" }, null], learned: { entries: [{ id: "x:1", loop: "x", what: "kept" }, { what: "no id" }] }, changed: null, bets: [1] };
    installFetch(odd as unknown as LearningBook);
    show();
    expect((await rows()).map((el) => within(el).getByTestId("lb-what").textContent)).toEqual(["kept"]);
    expect((await openDetail("x:1")).getByTestId("lb-seen").textContent).toBe("Not measured.");
  });

  it("says what failed when the book cannot be loaded", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 500, json: async () => ({ detail: "boom" }) }) as Response));
    show();
    expect((await screen.findByTestId("lb-error")).textContent).toMatch(/could not be loaded \(boom\)/);
  });

  it("says a paused memory and offers to resume it, whatever its route's body", async () => {
    installFetch(
      book({
        loops: [
          head("memory", "agent-instructions", { state: "paused", control: { ...MEMORY_PAUSE, body: {} } }),
          head("folio", "folio"),
          head("self_build", "self-build"),
          head("self_improvement", "self-improvement", { state: "stopped", control: pause("/api/self-improvement/pause", false) }),
        ],
      }),
    );
    show();
    await rows();
    expect(screen.getAllByTestId("lb-held").map((el) => el.textContent)).toEqual([
      " · Memory and notes paused",
      " · Self-improvement stopped",
    ]);
    fireEvent.click(screen.getByTestId("lb-loops-toggle"));
    const loops = screen.getAllByTestId("lb-loop");
    expect(within(loops[0]).getByTestId("lb-loop-state").textContent).toBe("Paused");
    expect(within(loops[0]).getByTestId("lb-loop-control").textContent).toBe("Resume");
    expect(within(loops[3]).getByTestId("lb-loop-control").textContent).toBe("Resume");
  });

  it("marks what began or ended after the last look, and nothing at the look itself", async () => {
    const last = NOW - 3 * DAY;
    window.localStorage.setItem(LAST_LOOK_KEY, String(last));
    const atTheLook = entry({ id: "memory:same", loop: "memory", track: "learned", what: "Seen at the look", at_ms: last });
    const justAfter = entry({ id: "memory:after", loop: "memory", track: "learned", what: "Just after", at_ms: last + 1 });
    // Went into effect long before the last look, taken back by the assistant after it.
    const takenBack = entry({
      ...SETTING,
      state: "taken_back",
      at_ms: last - 5 * DAY,
      ended_ms: NOW - 2 * 3_600_000,
      ended_by: "assistant",
      actions: { take_back: null, lock: null },
    });
    // Ended exactly at the last look: seen then.
    const endedAtTheLook = entry({ ...BUILD, state: "taken_back", at_ms: last - DAY, ended_ms: last, actions: { take_back: null, lock: null } });
    installFetch(
      book({
        since: { since_ms: last, learned: 1, changed: 1 },
        learned: { entries: [justAfter, atTheLook], total: 2, next_before_ms: null },
        changed: { entries: [endedAtTheLook, takenBack], total: 2, next_before_ms: null },
      }),
    );
    show();
    await rows();
    const marked = (id: string) => within(row(id)).queryByTestId("lb-new") !== null;
    expect([marked(justAfter.id), marked(atTheLook.id), marked(takenBack.id), marked(endedAtTheLook.id)]).toEqual([
      true,
      false,
      true,
      false,
    ]);
    // Its line says when it was taken back, and it stands there in the list: newest
    // first by the times the rows show. The detail says by whom.
    expect(ids("changed")).toEqual([takenBack.id, endedAtTheLook.id]);
    expect(within(row(takenBack.id)).getByTestId("lb-meta").textContent).toBe("Self-improvement · Setting · Taken back · 2 hours ago");
    const detail = await openDetail(takenBack.id);
    expect(detail.getByTestId("lb-ended-by").textContent).toBe("By the assistant itself");
    expect(detail.getByTestId("lb-ended-by").previousElementSibling?.textContent).toBe("Taken back");
    // What let it in and what it did stay with it.
    expect(detail.getByTestId("lb-expected").textContent).toBe("To keep what let it in: better than without it, measured on 84 tasks.");
    expect(detail.getByTestId("lb-seen").textContent).toBe("Held again on 50 other tasks.");
    await closeDetail();
    // Taken back by the person; and a loop that does not say who leaves the line out.
    cleanup();
    installFetch(book({ changed: { entries: [{ ...takenBack, ended_by: "person" }, { ...endedAtTheLook, ended_by: "" }], total: 2, next_before_ms: null } }));
    show();
    await rows();
    expect((await openDetail(takenBack.id)).getByTestId("lb-ended-by").textContent).toBe("By you");
    await closeDetail();
    expect((await openDetail(endedAtTheLook.id)).queryByTestId("lb-ended-by")).toBeNull();
    expectNoRawKeys();
  });

  it("reads in German without a key or an English sentence of its own left over", async () => {
    setUiLanguage("de");
    await loadLocaleChunk("learning_book");
    await loadLocaleChunk("self_improvement");
    installFetch(book());
    show();
    await rows();
    expect(screen.getByTestId("lb-since").textContent).toBe("Bisher: 4 gelernt, 2 geändert"); // i18n-allow: German UI fixture.
    expect((await openDetail(CHECK.id)).getByTestId("lb-seen").textContent).toBe("Bestandene Läufe: 7 von 9."); // i18n-allow: German UI fixture.
    await closeDetail();
    expect((await openDetail(SETTING.id)).getByTestId("lb-take-back").textContent).toBe("Zurücknehmen"); // i18n-allow: German UI fixture.
    expectNoRawKeys();
  });
});

// ------------------------------------------------------------------ against the backend's paging

function lesson(i: number, at_ms = NOW - (1000 - i) * 60_000): BookEntry {
  return entry({ id: `folio:lesson:${i}`, loop: "folio", track: "learned", kind: "lesson", what: `Lesson ${i}`, at_ms });
}

function remembered(i: number, at_ms: number): BookEntry {
  return entry({ id: `memory:n${i}`, loop: "memory", track: "learned", what: `Note ${i}`, at_ms });
}

/** The backend's order (book.py): newest first, then by id. */
function newestFirst(a: BookEntry, b: BookEntry): number {
  return b.at_ms - a.at_ms || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
}

/**
 * A backend that pages exactly as `dodaios/learning_book/book.py` does, over
 * whatever `rows()` holds at the moment of each request: `loop` and `track`
 * narrow, `before_ms` pages back, twenty a page, entries of one instant never split.
 */
/** Answers `serve` holds back until `releaseHeld()`. */
const held: (() => void)[] = [];

function releaseHeld(): void {
  for (const go of held.splice(0)) go();
}

function serve(rows: () => BookEntry[], hold: (url: URL) => boolean = () => false): string[] {
  const asked: string[] = [];
  const page = (all: BookEntry[], before: number | null): TrackPage => {
    const sorted = [...all].sort(newestFirst);
    const older = sorted.filter((row) => before === null || row.at_ms < before);
    const shown = older.slice(0, 20);
    if (older.length > 20) shown.push(...older.slice(20).filter((row) => row.at_ms === shown[shown.length - 1].at_ms));
    const more = older.length > shown.length;
    return { entries: shown, total: sorted.length, next_before_ms: more ? shown[shown.length - 1].at_ms : null };
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://book");
      asked.push(`${url.pathname}${url.search}`);
      if (hold(url)) await new Promise<void>((go) => held.push(go));
      const params = url.searchParams;
      const loop = params.get("loop");
      const track = params.get("track");
      const before = params.has("before_ms") ? Number(params.get("before_ms")) : null;
      const of = (name: "learned" | "changed") =>
        track && track !== name ? null : page(rows().filter((row) => row.track === name && (!loop || row.loop === loop)), before);
      const body = { ...book(), learned: of("learned"), changed: of("changed") };
      return { ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) } as Response;
    }),
  );
  return asked;
}

/** Open the learned section in full and page back until it holds `count` rows. */
async function openLearnedInFull(count: number): Promise<void> {
  await rows();
  fireEvent.click(within(section("learned")).getByTestId("lb-view-all"));
  while (ids("learned").length < count) {
    await waitFor(() => expect((within(section("learned")).getByTestId("lb-earlier") as HTMLButtonElement).disabled).toBe(false));
    const before = ids("learned").length;
    fireEvent.click(within(section("learned")).getByTestId("lb-earlier"));
    await waitFor(() => expect(ids("learned").length).toBeGreaterThan(before));
  }
}

describe("LearningBookView paging while the loops change", () => {
  it("shows every entry exactly once when new ones arrive above open earlier pages", async () => {
    let all = Array.from({ length: 30 }, (_, i) => lesson(i + 1));
    serve(() => all);
    const client = show();
    await openLearnedInFull(30);
    expect(ids("learned")).toEqual([...all].sort(newestFirst).map((row) => row.id));

    // Five new lessons; FolioChanged reads the book again.
    all = [...all, ...Array.from({ length: 5 }, (_, i) => lesson(31 + i))];
    await loopsChanged(client);
    await waitFor(() => expect(ids("learned")).toEqual([...all].sort(newestFirst).map((row) => row.id)));
  });

  it("never shows an entry twice when the newest ones leave or one moves back in time", async () => {
    const warnings = vi.spyOn(console, "error").mockImplementation(() => {});
    let all = Array.from({ length: 30 }, (_, i) => lesson(i + 1));
    serve(() => all);
    const client = show();
    await openLearnedInFull(30);

    // Three of the newest leave: what was below them moves up one page.
    all = all.filter((row) => !["folio:lesson:30", "folio:lesson:29", "folio:lesson:28"].includes(row.id));
    await loopsChanged(client);
    await waitFor(() => expect(ids("learned")).toEqual([...all].sort(newestFirst).map((row) => row.id)));

    // One of the newest page is dated earlier now: it moves into the page below.
    all = all.map((row) => (row.id === "folio:lesson:25" ? lesson(25, NOW - 2000 * 60_000) : row));
    await loopsChanged(client);
    await waitFor(() => expect(ids("learned")).toEqual([...all].sort(newestFirst).map((row) => row.id)));
    expect(new Set(ids("learned")).size).toBe(ids("learned").length);
    expect(warnings.mock.calls.filter((call) => String(call[0]).includes("same key"))).toEqual([]);
    warnings.mockRestore();
  });

  it("reaches a loop's rows from its pill however far back they are", async () => {
    // The 24 newest are Folio's: the head's first page holds none of the memory.
    const all = [...Array.from({ length: 24 }, (_, i) => lesson(i + 1)), ...[1, 2, 3].map((i) => remembered(i, NOW - 5000 * 60_000 - i))];
    const asked = serve(() => all);
    show();
    await rows();
    expect(ids("learned").every((id) => id?.startsWith("folio:"))).toBe(true);

    pick("memory");
    await waitFor(() => expect(ids("learned")).toEqual(["memory:n1", "memory:n2", "memory:n3"]));
    expect(asked).toContain("/api/learning-book?track=learned&loop=memory");
    expect(within(section("learned")).queryByTestId("lb-empty")).toBeNull();
    expect(within(section("learned")).queryByTestId("lb-view-all")).toBeNull();
    expect(within(section("changed")).getByTestId("lb-empty").textContent).toBe("Nothing here from Memory and notes.");

    // Folio's own rows page back under its pill too.
    pick("folio");
    await waitFor(() => expect(ids("learned").length).toBe(6));
    await openLearnedInFull(24);
    expect(ids("learned")).toEqual(all.filter((row) => row.loop === "folio").sort(newestFirst).map((row) => row.id));
  });
});

describe("LearningBookView while a read is under way", () => {
  afterEach(() => releaseHeld());

  it("offers no earlier page while the open pages are read again", async () => {
    const all = Array.from({ length: 30 }, (_, i) => lesson(i + 1));
    let holding = false;
    const asked = serve(() => all, () => holding);
    const client = show();
    await rows();
    fireEvent.click(within(section("learned")).getByTestId("lb-view-all"));
    const earlier = () => within(section("learned")).getByTestId("lb-earlier") as HTMLButtonElement;
    await waitFor(() => expect(earlier().disabled).toBe(false));

    // A loop changed: the open pages are read again from the newest down. A page asked
    // for now would be anchored at a page about to change, so the button waits.
    holding = true;
    act(() => {
      void client.invalidateQueries({ queryKey: ["learning-book"] });
    });
    await waitFor(() => expect(earlier().disabled).toBe(true));
    const before = asked.length;
    fireEvent.click(earlier());
    expect(asked.slice(before).filter((url) => url.includes("before_ms"))).toEqual([]);

    holding = false;
    releaseHeld();
    await waitFor(() => expect(earlier().disabled).toBe(false));
    fireEvent.click(earlier());
    await waitFor(() => expect(ids("learned").length).toBe(30));
  });

  it("shows no other loop's rows under a pill before that loop's own page arrives", async () => {
    const all = [...Array.from({ length: 8 }, (_, i) => lesson(i + 1)), remembered(1, NOW - 5000 * 60_000)];
    serve(() => all, (url) => url.searchParams.has("loop"));
    show();
    await rows();
    expect(ids("learned").some((id) => id?.startsWith("folio:"))).toBe(true);

    pick("memory");
    await waitFor(() => expect(within(section("learned")).getByTestId("lb-track-loading")).toBeTruthy());
    expect(ids("learned")).toEqual([]);
    expect(ids("changed")).toEqual([]);

    releaseHeld();
    await waitFor(() => expect(ids("learned")).toEqual(["memory:n1"]));
  });
});

describe("joinPages", () => {
  it("keeps the backend's order and each entry once", () => {
    const a = lesson(1, NOW - 10);
    const b = lesson(2, NOW - 20);
    const c = lesson(3, NOW - 20);
    const pages: TrackPage[] = [
      { entries: [a, b], total: 3, next_before_ms: NOW - 20 },
      { entries: [b, c], total: 3, next_before_ms: null },
    ];
    expect(joinPages([...pages, null]).map((row) => row.id)).toEqual([a.id, b.id, c.id]);
  });

  it("orders by the time a row shows: when it ended, if it ended later than it began", () => {
    const fresh = lesson(1, NOW - 3 * DAY);
    const ended = entry({ ...BUILD, id: "self_build:old", at_ms: NOW - 10 * DAY, state: "archived", ended_ms: NOW - DAY });
    expect(joinPages([{ entries: [fresh, ended], total: 2, next_before_ms: null }]).map((row) => row.id)).toEqual([ended.id, fresh.id]);
  });
});

describe("LearningBookView rows in time", () => {
  /** Went into effect long ago, ended an hour ago; and two that began later, still in effect. */
  const ENDED = entry({
    ...SETTING,
    id: "self_improvement:old",
    state: "taken_back",
    at_ms: NOW - 20 * DAY,
    ended_ms: NOW - 3_600_000,
    ended_by: "person",
    actions: { take_back: null, lock: null },
  });

  it("reads newest first by the times the rows show", async () => {
    installFetch(book({ changed: { entries: [BUILD, SETTING, ENDED], total: 3, next_before_ms: null } }));
    show();
    await rows();
    expect(ids("changed")).toEqual([ENDED.id, BUILD.id, SETTING.id]);
    const times = within(section("changed"))
      .getAllByTestId("lb-when")
      .map((el) => el.textContent);
    expect(times).toEqual([" · 1 hour ago", " · 4 days ago", " · 6 days ago"]);
    cleanup();
    // A row another version wrote with its end before its start still shows the time it is listed at.
    const odd = entry({ ...BUILD, id: "self_build:odd", state: "archived", at_ms: NOW - 2 * DAY, ended_ms: NOW - 5 * DAY });
    installFetch(book({ changed: { entries: [odd, SETTING], total: 2, next_before_ms: null } }));
    show();
    await rows();
    expect(ids("changed")).toEqual([odd.id, SETTING.id]);
    expect(within(row(odd.id)).getByTestId("lb-when").textContent).toBe(" · 2 days ago");
  });

  it("ends every row's line with its time, which the facts give way to on a narrow window", async () => {
    installFetch(book({ changed: { entries: [BUILD, SETTING, ENDED], total: 3, next_before_ms: null } }));
    show();
    for (const el of await rows()) {
      const meta = within(el).getByTestId("lb-meta");
      const when = within(el).getByTestId("lb-when");
      const facts = within(el).getByTestId("lb-facts");
      expect(meta.lastElementChild).toBe(when);
      expect(when.textContent!.startsWith(" · ")).toBe(true);
      expect(meta.textContent).toBe(`${facts.textContent}${when.textContent}`);
      // jsdom lays nothing out, so the classes that do it on screen are pinned, each for what it does.
      // The row sets the icon, the column and the mark side by side, from the top;
      const button = within(el).getByTestId("lb-row");
      expect(button.classList).toContain("flex");
      expect(button.classList).toContain("items-start");
      // the column takes the room they leave and may narrow below its text,
      expect(new Set(meta.parentElement!.classList)).toEqual(new Set(["min-w-0", "flex-1"]));
      // so the title stays on one line, cut with an ellipsis,
      const what = within(el).getByTestId("lb-what");
      expect(what.classList).toContain("block");
      expect(what.classList).toContain("truncate");
      // and so does the quiet line under it: one flex row that neither wraps nor stacks,
      expect(new Set(meta.classList)).toEqual(new Set(["mt-0.5", "flex", "min-w-0", "text-meta", "text-muted-foreground"]));
      // in which only the facts give way, with an ellipsis,
      expect(new Set(facts.classList)).toEqual(new Set(["min-w-0", "truncate"]));
      // while the time keeps its width and the space before its " · ", which a flex item would drop.
      expect(new Set(when.classList)).toEqual(new Set(["shrink-0", "whitespace-pre"]));
    }
  });

  it("ends the line with the facts when the loop keeps no time for the entry", async () => {
    // A stamp the backend could not read arrives as 0 (soul_routes._stamp_ms).
    const timeless = entry({ id: "memory:t0", loop: "memory", track: "learned", what: "Likes tea.", at_ms: 0 });
    installFetch(book({ learned: { entries: [MEMORY, timeless], total: 2, next_before_ms: null } }));
    show();
    await rows();
    const line = within(row(timeless.id));
    expect(line.queryByTestId("lb-when")).toBeNull();
    expect(line.getByTestId("lb-meta").textContent).toBe("Memory and notes · Memory · In effect");
    const detail = await openDetail(timeless.id);
    expect(detail.getByTestId("lb-detail-meta").textContent).toBe("Memory and notes · Memory · In effect");
  });

  it("takes a how-to note back through Self-improvement's own Undo", async () => {
    const calls = installFetch(book());
    show();
    await rows();
    const detail = await openDetail(NOTE.id);
    fireEvent.click(detail.getByTestId("lb-take-back"));
    await waitFor(() => expect(row(NOTE.id).getAttribute("data-state")).toBe("taken_back"));
    expect(calls.find((c) => c.method === "POST")).toEqual({ url: "/api/self-improvement/changes/c2/undo", method: "POST", body: {} });
    expect(useEventStore.getState().toasts).toEqual([]);
  });
});

// ------------------------------------------------------------------ every number a count

function policyChange(admitted: Record<string, unknown>, claim: { branch: string; target: string } | null) {
  return {
    id: "p1",
    surface: "coding_policy",
    target: "policy:backend#active",
    state: "live",
    after: { hold: true, p_max: 2, evidence_wait_s: 600, lines: [] },
    policy: { cell: "backend", slot: "active", domain: "backend", model: "(default)", harness: "cli 1.2", kinds: ["hold"], lines: [], claim },
    admitted,
  };
}

function changeEntry(id: string, change: Record<string, unknown>, admitted: Record<string, unknown>): BookEntry {
  return entry({
    id: `self_improvement:${id}`,
    loop: "self_improvement",
    track: "changed",
    kind: String(change.surface) === "coding_policy" ? "coding_policy" : "parameter",
    source: { loop: "self_improvement", section: "self-improvement", ref: id, evidence: "", count: Number(admitted.n) },
    expected: { kind: "admitted", ...admitted },
    observed: { measured: true, kind: "check", verdict: "accept", n: 41 },
    facts: { state: "live", change: { ...change, admitted } },
  });
}

describe("LearningBookView numbers", () => {
  it("says what a change was expected to do in counts, never in points or a share", async () => {
    // The real shapes of `admitted` (dodaios/rsi/overview.py, dodaios/rsi/trainer.py).
    const better = { step: "admit", verdict: "accept", n: 159, diff: 0.554, low: 0.455, high: 0.69, cost_diff: 150, domain: "recall" };
    const cheaper = { step: "admit", verdict: "accept", n: 84, diff: 0, low: -0.01, high: 0.01, cost_diff: -100, domain: "recall" };
    const pass = {
      step: "admit", verdict: "accept", n: 65, n_reference: 65, metric: "pass", diff: 0.277, low: 0.05, high: null,
      arms: { candidate: { n: 65, pass: 0.923 }, reference: { n: 65, pass: 0.646 } },
    };
    const cost = { step: "admit", verdict: "accept", n: 40, n_reference: 38, metric: "cost", diff: 0.012, low: 0.004, high: null };
    const param = (id: string) => ({ id, surface: "parameter", target: "recall.min_score", state: "live", before: 2, after: 4, default: 2, doc: "" });
    const entries = [
      changeEntry("s1", param("s1"), better),
      changeEntry("s2", param("s2"), cheaper),
      // A coding rule whose claim is none of the known kinds says its proof instead.
      changeEntry("r1", policyChange(pass, { branch: "A", target: "churn" }), pass),
      changeEntry("r2", policyChange(cost, null), cost),
    ];
    installFetch(book({ changed: { entries, total: entries.length, next_before_ms: null } }));
    show();
    await rows();
    const expected: Record<string, string> = {
      "self_improvement:s1": "To keep what let it in: better than without it, measured on 159 tasks.",
      "self_improvement:s2": "To keep what let it in: as good for less, measured on 84 tasks.",
      "self_improvement:r1": "To keep what let it in: 60 of 65 requests passed, against 42 of 65 without it.",
      "self_improvement:r2": "To keep what let it in: less cost per request, measured on 40 requests against 38 without it.",
    };
    for (const row of entries) {
      const detail = await openDetail(row.id);
      expect(detail.getByTestId("lb-expected").textContent).toBe(expected[row.id]);
      for (const part of ["lb-from", "lb-expected", "lb-seen"]) {
        const text = detail.getByTestId(part).textContent ?? "";
        // No share, no points, no decimal and no signed difference: whole counts only.
        expect(text, `${row.id} ${part}`).not.toMatch(/[%％]|points|\d[.,]\d|[+−]\d/);
      }
      await closeDetail();
    }
    expectNoRawKeys();
  });

  it("words a value of Folio's rules by its title, and its proof in decisions drawn by lot", async () => {
    const counts = {
      decisions: 24,
      learned: { agree: 12, clean: 9 },
      fixed: { agree: 10, clean: 6 },
      mastered: { learned: 0, fixed: 0, of: 26 },
      need: 20,
      too_few: false,
    };
    const admitted = { step: "admit", verdict: "accept", n: 24, diff: 0.125, low: 0.02, high: 0.23, cost_diff: 0, domain: "folio", counts };
    const change = {
      id: "f1",
      surface: "folio_policy",
      target: "choice.sources",
      state: "trial",
      before: ["issue", "scout", "signal", "idea"],
      after: ["scout", "issue", "signal", "idea"],
      default: ["issue", "scout", "signal", "idea"],
      doc: "Among equal kinds of work, whose proposal starts first.",
    };
    const folio = { ...changeEntry("f1", change, admitted), kind: "folio_policy" };
    installFetch(book({ changed: { entries: [folio], total: 1, next_before_ms: null } }));
    show();
    await rows();
    const detail = await openDetail(folio.id);
    expect(detail.getByTestId("lb-detail-what").textContent).toBe(
      "Whose proposals start first among equal work: open issues, then found in the code, then team talk, then ideas → found in the code, then open issues, then team talk, then ideas",
    );
    expect(detail.getByTestId("lb-expected").textContent).toBe(
      "To keep what let it in: merged as built in 9 of 24 decisions drawn by lot, the fixed rule in 6 of 24.",
    );
    expect(detail.getByTestId("lb-from").textContent).toContain("measured on 24 decisions drawn by lot");
    // Kept on its trial: on the decisions drawn by lot since it went in.
    expect(detail.getByTestId("lb-seen").textContent).toBe("Held on 41 new decisions drawn by lot.");
    for (const part of ["lb-from", "lb-expected", "lb-seen"]) {
      expect(detail.getByTestId(part).textContent ?? "").not.toMatch(/[%％]|points|tasks|\d[.,]\d|[+−]\d/);
    }
    expectNoRawKeys();
  });

  it("words the first learned value of a setting from its shipped value, as the backend sends it", async () => {
    const counts = { decisions: 24, learned: { agree: 12, clean: 9 }, fixed: { agree: 10, clean: 6 }, mastered: { learned: 0, fixed: 0, of: 26 }, need: 20, too_few: false };
    const admitted = { step: "admit", verdict: "accept", n: 24, diff: 0.1, low: 0.02, high: 0.2, cost_diff: 0, domain: "folio", split: "gate", counts };
    // The overview sends `before: null` for a value learned on top of nothing.
    const change = { id: "f4", surface: "folio_policy", target: "cell.mastered_span", state: "trial", before: null, after: 4, default: 5, doc: "" };
    const first = { ...changeEntry("f4", change, admitted), kind: "folio_policy" };
    installFetch(book({ changed: { entries: [first], total: 1, next_before_ms: null } }));
    show();
    await rows();
    const detail = await openDetail(first.id);
    expect(detail.getByTestId("lb-detail-what").textContent).toBe("Last runs a kind of work is judged mastered over: 5 → 4");
    expectNoRawKeys();
  });

  it("says what a recheck of a value of Folio's rules was measured on, and a take-back without a replay", async () => {
    const counts = { decisions: 48, learned: { agree: 20, clean: 30 }, fixed: { agree: 20, clean: 12 }, mastered: { learned: 0, fixed: 0, of: 48 }, need: 0, too_few: false };
    const admitted = { step: "admit", verdict: "accept", n: 24, diff: 0.1, low: 0.02, high: 0.2, cost_diff: 0, domain: "folio", split: "gate", counts };
    const base = { surface: "folio_policy", target: "choice.sources", state: "live", before: null, after: ["scout", "issue", "signal", "idea"], default: ["issue", "scout", "signal", "idea"] };
    const recheck = { ...admitted, step: "settle", n: 48, split: "recheck" };
    const rechecked = { ...changeEntry("f2", { ...base, id: "f2", last_check: recheck }, admitted), kind: "folio_policy" };
    rechecked.observed = { measured: true, kind: "check", verdict: "accept", n: 48 };
    const gone = { ...admitted, step: "settle", verdict: "reject", n: 0, split: "check" };
    const restless = { ...changeEntry("f3", { ...base, id: "f3", last_check: gone }, admitted), kind: "folio_policy" };
    restless.observed = { measured: true, kind: "check", verdict: "reject", n: 0 };
    installFetch(book({ changed: { entries: [rechecked, restless], total: 2, next_before_ms: null } }));
    show();
    await rows();
    let detail = await openDetail(rechecked.id);
    expect(detail.getByTestId("lb-seen").textContent).toBe(
      "Held again on 48 decisions drawn by lot from the half the learner never sees, across the whole log.",
    );
    detail = await openDetail(restless.id);
    expect(detail.getByTestId("lb-seen").textContent).toBe("Taken back: it had no effect in this version.");
    expectNoRawKeys();
  });
});
