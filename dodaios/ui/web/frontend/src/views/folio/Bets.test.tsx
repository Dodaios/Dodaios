/**
 * Feature bets on the project's page (#2360): a "Bets" section of rows above
 * the ideas, which invites the person to confirm a charter while none is in
 * force; a bet's detail over the list with the decision under its title, the
 * case, where it came from, the nearest capability and its stage; a folded
 * "Refused" section with the limit each candidate crossed; the split of
 * self-started work as one control in the project's head; and the capability
 * map on the charter's page with the person's reword and removal.
 *
 * The backend is held in memory as the routes answer (dodaios/folio/bets.py,
 * dodaios/ui/web/folio_routes.py, tests/unit/folio/test_bets_page_routes.py):
 * a "not this" keeps the reason as sent on the result and on the decision, a
 * candidate of any round is read by its id, and a backend without bets answers 404.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { FolioView } from "@/views/FolioView";
import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import { CHARTER_SECTIONS, type Charter } from "@/lib/folioCharterApi";
import type { FolioCapabilityMap } from "@/lib/folioApi";
import { useEventStore } from "@/store/events";
import { workingOverview } from "@/views/folio/testFixtures";

type Call = { url: string; method: string; body: Record<string, unknown> | undefined };
type Raw = Record<string, unknown>;

const MINUTE = 60_000;
const DAY = 24 * 60 * MINUTE;

/** The time the test starts at, read once, so every fixture time is fixed against it. */
let start: number;

const noLines = () => Object.fromEntries(CHARTER_SECTIONS.map((s) => [s, []])) as unknown as Charter["sections"];

function charterOf(state: Charter["state"]): Charter {
  const sections = noLines();
  if (state !== "none") {
    sections.limits = [{ id: "l1", text: "No change may need a server of our own.", by: "person", file: "", quote: "", change: "", at_ms: start - DAY }];
  }
  const inForce = state === "confirmed" || state === "amendment";
  return {
    project: "harbor-notes",
    state,
    in_force: inForce,
    stamp: 7,
    revision: "a".repeat(40),
    confirmed_ms: inForce ? start - DAY : 0,
    drafted_ms: state === "none" ? 0 : start - DAY,
    changed_ms: 0,
    sections,
    removed: noLines(),
    missing: [],
    drafted: state === "none" ? 0 : 1,
    kept: state === "none" ? 0 : 1,
  };
}

const CASE = {
  problem: "Field engineers lose notes when two of them edit one board offline.",
  audience: "Field engineers who work offline.",
  why_now: "Three issues this month name lost notes.",
  proof: "Two people edit one board offline and both edits survive.",
  ends: "Fewer than five merges in two weeks.",
  cost: "None: it runs on the device.",
  surface: "One menu entry on a board.",
  replaces: "It moves into the board's share menu.",
  services: [],
  switch: "folio_bet_board_merge",
  new_place: false,
};

/** A bet as `GET /projects/{key}/bets` answers it (bets.to_json). */
function betOf(id: string, stage: string, over: Raw = {}): Raw {
  return {
    id,
    project: "harbor-notes",
    opportunity: "",
    title: `Merge boards edited offline (${id})`,
    case: CASE,
    measure: { kind: "uses", at_least: 5, days: 14, name: "" },
    measure_fixed: false,
    new_place: false,
    stage,
    removal: { prompt: "", tries: 0, waits: "" },
    prototype: { branch: "", run: "", ready: false, pr: null, established: "" },
    trial: { run: "", landed_ms: 0, deadline_ms: 0 },
    reading: { count: 0, of: 5, at_ms: 0, unreadable: false },
    result: {},
    decisions: [],
    created_ms: start - 30 * MINUTE,
    updated_ms: start - 20 * MINUTE,
    trial_ms: 0,
    ended_ms: 0,
    ...over,
  };
}

const prototyped = (ready: boolean, pr: Raw | null = null): Raw => ({
  branch: "folio/bet-b1",
  run: "",
  ready,
  pr,
  established: ready ? "Two offline edits of one board merge without a conflict." : "",
});

/** Each stage, with what it is made of on the backend. */
const STAGED: Record<string, () => Raw> = {
  case: () => betOf("b1", "case"),
  prototype: () => betOf("b1", "prototype", { prototype: prototyped(true, { number: 41, url: "https://github.com/example/harbor-notes/pull/41" }) }),
  trial: () =>
    betOf("b1", "trial", {
      prototype: prototyped(true),
      measure_fixed: true,
      trial: { run: "r9", landed_ms: start - 2 * DAY, deadline_ms: start + 12 * DAY },
      reading: { count: 2, of: 5, at_ms: start - MINUTE, unreadable: false },
      trial_ms: start - 3 * DAY,
      decisions: [
        { step: "prototype", at_ms: start - 5 * DAY, reason: "" },
        { step: "trial", at_ms: start - 3 * DAY, reason: "" },
      ],
    }),
  removing: () => betOf("b1", "removing", { removal: { prompt: "", tries: 2, waits: "failed" }, trial_ms: start - 20 * DAY }),
  restoring: () => betOf("b1", "restoring", { trial_ms: start - 20 * DAY }),
  kept: () =>
    betOf("b1", "kept", {
      trial_ms: start - 20 * DAY,
      result: { code: "used", count: 6, at_least: 5, days: 14 },
      ended_ms: start - MINUTE,
    }),
  removed: () =>
    betOf("b1", "removed", {
      trial_ms: start - 20 * DAY,
      result: { code: "unused", count: 1, at_least: 5, days: 14 },
      ended_ms: start - MINUTE,
    }),
  dropped: () =>
    betOf("b1", "dropped", {
      result: { code: "dropped", reason: "Not for crews without a network." },
      decisions: [{ step: "drop", at_ms: start - MINUTE, reason: "Not for crews without a network." }],
      ended_ms: start - MINUTE,
    }),
  shelved: () => betOf("b1", "shelved", { prototype: prototyped(true), result: { code: "shelved", branch: "folio/bet-b1" }, ended_ms: start - MINUTE }),
};

const OPEN = ["case", "prototype", "trial", "removing", "restoring"];
const PAST_CASE = ["prototype", "trial", "removing", "restoring"];

const ROUND = (candidates: Raw[]) => [{ project: "harbor-notes", round: { at_ms: start - 2 * MINUTE }, candidates }];
const candidateOf = (id: string, state: string, over: Raw = {}): Raw => ({
  id,
  project: "harbor-notes",
  source: "need",
  move: "combine",
  title: `Candidate ${id}`,
  text: "Sync every board through a hosted relay.",
  state,
  reason: { code: "", limit: "", limits: [], why: "", final: false },
  reshaped_from: "",
  at_ms: start - 2 * MINUTE,
  ...over,
});
/** A candidate a hard limit of the charter refused, as opportunities._refuse writes it. */
const refusedOf = (id: string, limit: string, over: Raw = {}, reason: Raw = {}): Raw =>
  candidateOf(id, "refused", { reason: { code: "limit", limit, limits: [limit], why: "", final: false, ...reason }, ...over });

const MAP: FolioCapabilityMap = {
  project: "harbor-notes",
  revision: "b".repeat(40),
  complete: false,
  surfaces: { sorted: 4, of: 6 },
  stale: { count: 1, of: 3 },
  entries: [
    {
      id: "c1",
      project: "harbor-notes",
      job: "Share a board with a colleague",
      area: "sharing",
      state: "current",
      edited: false,
      revision: "b".repeat(40),
      evidence: [
        { kind: "route", path: "server/share.py", text: "/boards/{id}/share", gone: false },
        { kind: "doc", path: "README.md", text: "Sharing", gone: true },
      ],
      created_ms: 0,
      updated_ms: 0,
    },
    {
      id: "c2",
      project: "harbor-notes",
      job: "Export a board as Markdown",
      area: "boards",
      state: "stale",
      edited: true,
      revision: "b".repeat(40),
      evidence: [{ kind: "command", path: "cli.py", text: "export", gone: true }],
      created_ms: 0,
      updated_ms: 0,
    },
    { id: "c3", project: "harbor-notes", job: "Open a board offline", area: "boards", state: "current", edited: false, revision: "b".repeat(40), evidence: [], created_ms: 0, updated_ms: 0 },
  ],
};

/** The map with the times bets.py's sibling, capabilities.py, keeps: c3 came on last, c2 changed since it came. */
function timedMap(): FolioCapabilityMap {
  const at: Record<string, [number, number]> = {
    c1: [start - 3 * DAY, start - 3 * DAY],
    c2: [start - 5 * DAY, start - 2 * 60 * MINUTE],
    c3: [start - 60 * MINUTE, start - 60 * MINUTE],
  };
  return { ...MAP, entries: MAP.entries.map((entry) => ({ ...entry, created_ms: at[entry.id][0], updated_ms: at[entry.id][1] })) };
}

let charter: Charter;
/** The bets the backend holds; `null`: a backend without the bets API. */
let bets: Raw[] | null;
let shares: Record<string, number>;
let rounds: Raw[];
let map: FolioCapabilityMap | null;
/** Candidates of earlier rounds, which only the read by id still finds. */
let earlier: Raw[];
/** What the map holds nearest to a bet; `undefined`: its first entry. */
let nearest: FolioCapabilityMap["entries"] | undefined;
let tooFew: boolean;
let charterFails: boolean;
let calls: Call[];
let failing: Record<string, [number, string]>;

function betsPage(): Raw {
  const held = bets ?? [];
  return {
    project: "harbor-notes",
    bets: held,
    cases: { waiting: held.filter((bet) => bet.stage === "case").length, of: 3 },
    past_case: { open: held.filter((bet) => PAST_CASE.includes(String(bet.stage))).length, of: 1 },
    shares: tooFew
      ? { shares, starts: { upkeep: 2, improvement: 1, bets: 0 }, total: 3, days: 30, too_few: true, needed: 10, discovery: shares.bets > 0 }
      : { shares, starts: { upkeep: 7, improvement: 2, bets: 1 }, total: 10, days: 30, too_few: false, needed: 10, discovery: shares.bets > 0 },
  };
}

/** The routes as the backend answers them, in memory. */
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
    if (url === "/api/folio") {
      return json({ ...workingOverview(start), opportunities: rounds, capabilities: map ? [map] : [] });
    }
    if (/\/projects\/[^/]+\/charter$/.test(url)) return charterFails ? json({ detail: "charter_unreadable" }, 500) : json(charter);
    if (url === "/api/folio/projects/harbor-notes/bets") return bets === null ? json({ detail: "Not Found" }, 404) : json(betsPage());
    if (url.startsWith("/api/folio/projects/harbor-notes/capabilities/nearest?text=")) {
      return json({ project: "harbor-notes", entries: nearest ?? (map ? [map.entries[0]] : []) });
    }
    const one = /^\/api\/folio\/projects\/harbor-notes\/opportunities\/([^/]+)$/.exec(url);
    if (one && method === "GET") {
      const found = [...earlier, ...rounds.flatMap((round) => round.candidates as Raw[])].find((known) => known.id === decodeURIComponent(one[1]));
      return found ? json(found) : json({ detail: "opportunity_unknown" }, 404);
    }
    if (url === "/api/folio/projects/harbor-notes/shares" && method === "PUT") {
      shares = body as Record<string, number>;
      return json(betsPage().shares);
    }
    const decided = /^\/api\/folio\/bets\/([^/]+)\/(\w+)$/.exec(url);
    if (decided && method === "POST" && bets) {
      const [, id, step] = decided;
      const now = Date.now();
      // As bets.check_reason keeps it: word for word; none, or only spaces, is "".
      const raw = typeof body?.reason === "string" ? body.reason : "";
      const said = step === "drop" && raw.trim() ? raw : "";
      bets = bets.map((bet) => {
        if (bet.id !== id) return bet;
        const decisions = [...(bet.decisions as Raw[]), { step, at_ms: now, reason: said }];
        if (step === "drop") return { ...bet, stage: "dropped", result: { code: "dropped", reason: said }, decisions, ended_ms: now };
        if (step === "prototype") return { ...bet, stage: "prototype", prototype: prototyped(false), decisions, updated_ms: now };
        if (step === "restore") return { ...bet, stage: "restoring", decisions, updated_ms: now };
        // As bets.end_trial: a trial that landed has its removal queued, one that did not stops.
        if (step === "end" && Number((bet.trial as Raw).landed_ms) > 0) return { ...bet, stage: "removing", decisions, updated_ms: now };
        if (step === "end") return { ...bet, stage: "shelved", result: { code: "trial_stopped" }, decisions, ended_ms: now };
        if (step === "uses") return { ...bet, reading: { ...(bet.reading as Raw), count: Number((bet.reading as Raw).count) + 1 } };
        return { ...bet, decisions, updated_ms: now };
      });
      return json(bets.find((bet) => bet.id === id));
    }
    const entry = /^\/api\/folio\/capabilities\/([^/]+)$/.exec(url);
    if (entry && map) {
      const [, id] = entry;
      if (method === "DELETE") {
        map = { ...map, entries: map.entries.filter((known) => known.id !== id) };
        return json({ ok: true });
      }
      if (method === "PUT") {
        map = { ...map, entries: map.entries.map((known) => (known.id === id ? { ...known, ...(body as object), edited: true } : known)) };
        return json(map.entries.find((known) => known.id === id));
      }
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

const sent = (suffix: string) => calls.filter((c) => c.method !== "GET" && c.url.endsWith(suffix));
const group = (id: string) => screen.queryByTestId(`folio-group-${id}`);
const rowsOf = (section: HTMLElement) => within(section).queryAllByTestId("folio-row");
/** A row's title as a sighted person reads it: the screen reader's state word left out. */
const titleOf = (row: HTMLElement) => {
  const node = within(row).getByTestId("folio-row-title").cloneNode(true) as HTMLElement;
  node.querySelectorAll(".sr-only").forEach((hidden) => hidden.remove());
  return node.textContent?.trim();
};
const metaOf = (row: HTMLElement) => within(row).getByTestId("folio-row-meta").textContent ?? "";

async function betsSection(): Promise<HTMLElement> {
  renderView();
  return screen.findByTestId("folio-group-bets");
}

async function openBet(): Promise<HTMLElement> {
  const section = await betsSection();
  fireEvent.click(rowsOf(section)[0]);
  return screen.findByTestId("folio-bet");
}

/** An ended bet: a row of the history. */
async function openEnded(): Promise<HTMLElement> {
  renderView();
  const row = await waitFor(() => {
    const found = rowsOf(screen.getByTestId("folio-group-past")).find((known) => titleOf(known)?.startsWith("Merge boards"));
    expect(found).toBeTruthy();
    return found!;
  });
  fireEvent.click(row);
  return screen.findByTestId("folio-bet");
}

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
  let clock = Date.now();
  vi.spyOn(Date, "now").mockImplementation(() => (clock += 1));
  start = Date.now();
  charter = charterOf("confirmed");
  bets = [];
  shares = { upkeep: 70, improvement: 20, bets: 10 };
  rounds = [];
  map = null;
  earlier = [];
  nearest = undefined;
  tooFew = false;
  charterFails = false;
  calls = [];
  failing = {};
  useEventStore.setState({ activeSection: "folio", toasts: [], assistantName: "Nova" });
  vi.stubGlobal("fetch", backend());
});

afterEach(() => {
  cleanup();
  setUiLanguage("en");
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the Bets section", () => {
  it("invites the person to confirm a charter while none is in force, and the row opens the charter", async () => {
    charter = charterOf("draft");
    const section = await betsSection();
    const rows = rowsOf(section);
    expect(rows).toHaveLength(1);
    expect(titleOf(rows[0])).toBe("Confirm a charter to get bets");
    expect(metaOf(rows[0])).toBe("A draft waits for you");
    // It stands above the ideas.
    const order = within(screen.getByTestId("folio-inbox"))
      .getAllByRole("heading", { level: 3 })
      .map((heading) => heading.textContent);
    expect(order.indexOf("Bets")).toBeLessThan(order.indexOf("Ideas"));
    expect(rawKeys()).toEqual([]);

    fireEvent.click(rows[0]);
    expect(await screen.findByTestId("folio-charter")).toBeTruthy();
    expect(screen.queryByTestId("folio-project")).toBeNull();
  });

  it("is not there while a charter is in force and no bet was proposed", async () => {
    renderView();
    await screen.findByTestId("folio-inbox");
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/bets"))).toBe(true));
    // The split is still there: the bets API answered.
    expect(await screen.findByTestId("folio-shares-open")).toBeTruthy();
    expect(group("bets")).toBeNull();
  });

  it("invites nobody while the charter cannot be read: an unknown charter is not a missing one", async () => {
    charterFails = true;
    renderView();
    await screen.findByTestId("folio-inbox");
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/charter"))).toBe(true));
    // The bets API answered: the split stands, and still no row asks for a charter.
    expect(await screen.findByTestId("folio-shares-open")).toBeTruthy();
    expect(group("bets")).toBeNull();
    expect(document.body.textContent).not.toContain("Confirm a charter to get bets");
  });

  it("shows nothing of bets on a backend without them: no section, no invitation, no split", async () => {
    bets = null;
    charter = charterOf("none");
    renderView();
    await screen.findByTestId("folio-inbox");
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/bets"))).toBe(true));
    expect(group("bets")).toBeNull();
    expect(screen.queryByTestId("folio-shares-open")).toBeNull();
  });

  it("lists the open bets newest first, a row each, and the ended ones in the history", async () => {
    bets = [
      betOf("b1", "case", { created_ms: start - 40 * MINUTE }),
      betOf("b2", "case", { created_ms: start - 10 * MINUTE, new_place: true }),
      { ...STAGED.trial(), id: "b3", title: "Merge boards edited offline (b3)" },
      { ...STAGED.kept(), id: "b4", title: "Pin a note to a board" },
    ];
    const section = await betsSection();
    // A case by when it was written, a bet past its case by when it last moved.
    expect(rowsOf(section).map(titleOf)).toEqual([
      "Merge boards edited offline (b2)",
      "Merge boards edited offline (b3)",
      "Merge boards edited offline (b1)",
    ]);
    const [newest, trial] = rowsOf(section);
    expect(metaOf(newest)).toBe("Case, waits for you · adds a new place · written 10 minutes ago");
    expect(metaOf(trial)).toMatch(/^Trial, 2 of 5 so far · updated /);
    const past = group("past")!;
    const kept = rowsOf(past).find((row) => titleOf(row) === "Pin a note to a board")!;
    expect(metaOf(kept)).toMatch(/^Kept · 6 of 5 · ended /);
    expect(document.body.textContent).not.toContain("%");
    expect(rawKeys()).toEqual([]);
  });

  it("brings no bet into a list cut down to one kind of work", async () => {
    bets = [STAGED.case()];
    await betsSection();
    fireEvent.click(within(screen.getByTestId("folio-kinds")).getAllByTestId("folio-kind")[1]);
    await waitFor(() => expect(group("bets")).toBeNull());
  });
});

describe("a bet, over the list", () => {
  it.each(Object.keys(STAGED))("reads at the %s stage with the decisions that stage takes", async (stage) => {
    bets = [STAGED[stage]()];
    const detail = OPEN.includes(stage) ? await openBet() : await openEnded();
    expect(detail.dataset.stage).toBe(stage);
    const steps = within(detail)
      .queryAllByRole("button")
      .map((button) => button.dataset.testid)
      .filter((id) => id && /^folio-bet-(prototype|drop|trial|shelve|end|restore|use)$/.test(id));
    const expected: Record<string, string[]> = {
      case: ["folio-bet-prototype", "folio-bet-drop"],
      prototype: ["folio-bet-trial", "folio-bet-shelve"],
      trial: ["folio-bet-end", "folio-bet-use"],
      removing: ["folio-bet-restore"],
      restoring: [],
      kept: [],
      removed: ["folio-bet-restore"],
      dropped: [],
      shelved: [],
    };
    expect(steps).toEqual(expected[stage]);
    // The case as written, where it came from, the nearest capability and the stage, at every stage.
    expect(within(detail).getByTestId("folio-bet-field-problem").textContent).toContain(CASE.problem);
    expect(within(detail).getByTestId("folio-bet-source")).toBeTruthy();
    expect(within(detail).getByTestId("folio-bet-nearest")).toBeTruthy();
    expect(within(detail).getByTestId("folio-bet-stage")).toBeTruthy();
    expect(Boolean(within(detail).queryByTestId("folio-bet-result"))).toBe(!OPEN.includes(stage));
    expect(detail.textContent).not.toContain("%");
    expect(rawKeys()).toEqual([]);
  });

  it("shows the case, where it came from and the capability nearest to it", async () => {
    map = MAP;
    rounds = ROUND([candidateOf("o1", "chosen", { source: "adjacent", move: "combine" })]);
    bets = [betOf("b1", "case", { opportunity: "o1" })];
    const detail = await openBet();
    expect(within(detail).getByTestId("folio-bet-field-services").textContent).toContain("None");
    expect(within(detail).getByTestId("folio-bet-field-measure").textContent).toContain("At least 5 uses you report within 14 days.");
    expect(within(detail).getByTestId("folio-bet-source-text").textContent).toBe("From two capabilities that go together, by the move: combine.");
    const nearest = await within(detail).findByTestId("folio-bet-nearest-entry");
    expect(nearest.textContent).toBe("Share a board with a colleague · Sharing");
    expect(within(detail).getByTestId("folio-bet-nearest-partial").textContent).toBe("The map is not complete yet: 4 of 6 parts sorted.");
    expect(calls.some((c) => c.url.includes("/capabilities/nearest?text=Merge%20boards"))).toBe(true);
    expect(rawKeys()).toEqual([]);
  });

  it("says where a bet came from after its round is no longer the newest", async () => {
    // Rounds come every week, a trial runs for weeks: the newest round no longer holds the bet's candidate.
    rounds = ROUND([candidateOf("o1", "chosen")]);
    earlier = [candidateOf("old-1", "chosen", { source: "outside", move: "transfer" })];
    bets = [{ ...STAGED.trial(), opportunity: "old-1" }];
    const detail = await openBet();
    await waitFor(() => expect(within(detail).getByTestId("folio-bet-source-text").textContent).toBe("From a public source, by the move: transfer."));
    expect(calls.some((c) => c.method === "GET" && c.url === "/api/folio/projects/harbor-notes/opportunities/old-1")).toBe(true);
  });

  it("reads no candidate the newest round already holds, and says so when none is left by that id", async () => {
    rounds = ROUND([candidateOf("o1", "chosen", { source: "transfer", move: "invert" })]);
    bets = [betOf("b1", "case", { opportunity: "o1" }), betOf("b2", "case", { opportunity: "gone-1", created_ms: start - 50 * MINUTE })];
    const section = await betsSection();
    fireEvent.click(rowsOf(section)[0]);
    const first = await screen.findByTestId("folio-bet");
    expect(within(first).getByTestId("folio-bet-source-text").textContent).toBe("From another field, by the move: invert a principle.");
    expect(calls.some((c) => c.url.includes("/opportunities/"))).toBe(false);
    fireEvent.click(screen.getByTestId("folio-back"));
    fireEvent.click(rowsOf(await screen.findByTestId("folio-group-bets"))[1]);
    const second = await screen.findByTestId("folio-bet");
    await waitFor(() => expect(within(second).getByTestId("folio-bet-source-text").textContent).toBe("From an earlier round of candidates."));
    expect(calls.filter((c) => c.url.endsWith("/opportunities/gone-1"))).toHaveLength(1);
  });

  it("marks the nearest capability when it is no longer found in the code", async () => {
    map = MAP;
    nearest = [MAP.entries[1]];
    bets = [STAGED.case()];
    const detail = await openBet();
    const entry = await within(detail).findByTestId("folio-bet-nearest-entry");
    expect(entry.dataset.state).toBe("stale");
    expect(entry.textContent).toBe("Export a board as Markdown · Boards · no longer found in the code");
  });

  it("says when a case was written directly", async () => {
    bets = [STAGED.case()];
    const detail = await openBet();
    expect(within(detail).getByTestId("folio-bet-source-text").textContent).toBe("Written as a case, not drafted from a candidate.");
    expect((await within(detail).findByTestId("folio-bet-nearest-none")).textContent).toBe("Nothing on the map shares its words.");
  });

  it("builds a prototype on the person's word", async () => {
    bets = [STAGED.case()];
    const detail = await openBet();
    fireEvent.click(within(detail).getByTestId("folio-bet-prototype"));
    await waitFor(() => expect(sent("/bets/b1/prototype")).toHaveLength(1));
    expect(sent("/bets/b1/prototype")[0].body).toEqual({});
    // The prototype is being built: the trial waits until it can be looked at.
    await waitFor(() => expect(screen.getByTestId("folio-bet").dataset.stage).toBe("prototype"));
    expect(screen.getByTestId("folio-bet-prototype-wait")).toBeTruthy();
    expect((screen.getByTestId("folio-bet-trial") as HTMLButtonElement).disabled).toBe(true);
  });

  it("keeps the reason of a 'Not this' word for word", async () => {
    bets = [STAGED.case()];
    const detail = await openBet();
    fireEvent.click(within(detail).getByTestId("folio-bet-drop"));
    const field = within(detail).getByTestId("folio-bet-reason") as HTMLTextAreaElement;
    const confirm = within(detail).getByTestId("folio-bet-drop-confirm") as HTMLButtonElement;
    // An empty reason is not sent.
    fireEvent.change(field, { target: { value: "   " } });
    expect(confirm.disabled).toBe(true);
    const reason = "  Not now:\n  crews in the field need *search* first, not merging.  ";
    fireEvent.change(field, { target: { value: reason } });
    fireEvent.click(confirm);
    await waitFor(() => expect(sent("/bets/b1/drop")).toHaveLength(1));
    expect(sent("/bets/b1/drop")[0].body).toEqual({ reason });
    // The bet ended; its detail shows the reason exactly as it was written.
    const kept = await screen.findByTestId("folio-bet-reason-kept");
    expect(kept.textContent).toBe(reason);
    expect(screen.getByTestId("folio-bet").dataset.stage).toBe("dropped");
    expect(screen.getByTestId("folio-bet-result-text").textContent).toBe("Not this.");
    // Kept where bets.py keeps it: on the result and on the decision, word for word.
    expect(bets![0].result).toEqual({ code: "dropped", reason });
    expect((bets![0].decisions as Raw[]).map((decision) => [decision.step, decision.reason])).toEqual([["drop", reason]]);
    expect(rawKeys()).toEqual([]);
  });

  it("reads a kept reason off the bet as GET /bets answers it, and none where the result has none", async () => {
    bets = [STAGED.dropped()];
    const detail = await openEnded();
    expect(within(detail).getByTestId("folio-bet-reason-kept").textContent).toBe("Not for crews without a network.");
    cleanup();
    // A bet a backend dropped before it kept reasons: the ending, and no quotation.
    bets = [betOf("b1", "dropped", { result: { code: "dropped" }, decisions: [{ step: "drop", at_ms: start - MINUTE }], ended_ms: start - MINUTE })];
    const bare = await openEnded();
    expect(within(bare).getByTestId("folio-bet-result-text").textContent).toBe("Not this.");
    expect(within(bare).queryByTestId("folio-bet-reason-kept")).toBeNull();
  });

  it("says why a decision was refused, beside the decision", async () => {
    bets = [STAGED.case()];
    failing = { "/bets/b1/prototype": [409, "bet_one_at_a_time"] };
    const detail = await openBet();
    fireEvent.click(within(detail).getByTestId("folio-bet-prototype"));
    expect((await within(detail).findByTestId("folio-bet-error")).textContent).toBe("Another bet is in prototype or trial. One at a time.");
  });

  it("says that a case waits while another bet is past its case", async () => {
    bets = [betOf("b1", "case", { created_ms: start - MINUTE }), { ...STAGED.trial(), id: "b2" }];
    const detail = await openBet();
    expect(detail.dataset.bet).toBe("b1");
    expect(within(detail).getByTestId("folio-bet-one-at-a-time").textContent).toBe(
      "Another bet is past its case (1 of 1). This one waits until it ends.",
    );
    // The prototype waits with it; "Not this" stays open.
    expect((within(detail).getByTestId("folio-bet-prototype") as HTMLButtonElement).disabled).toBe(true);
    expect((within(detail).getByTestId("folio-bet-drop") as HTMLButtonElement).disabled).toBe(false);
  });

  it("shows how to look at a prototype and what it established, then starts the trial", async () => {
    bets = [STAGED.prototype()];
    const detail = await openBet();
    const link = within(detail).getByTestId("folio-bet-look-pr") as HTMLAnchorElement;
    expect(link.textContent).toBe("Open pull request #41");
    expect(link.href).toBe("https://github.com/example/harbor-notes/pull/41");
    expect(within(detail).getByTestId("folio-bet-established").textContent).toBe("Two offline edits of one board merge without a conflict.");
    fireEvent.click(within(detail).getByTestId("folio-bet-trial"));
    await waitFor(() => expect(sent("/bets/b1/trial")).toHaveLength(1));
  });

  it("links a prototype's pull request only at a web address", async () => {
    bets = [betOf("b1", "prototype", { prototype: prototyped(true, { number: 41, url: "javascript:alert(1)" }) })];
    const detail = await openBet();
    expect(within(detail).queryByTestId("folio-bet-look-pr")).toBeNull();
    expect(detail.querySelector("a[href^='javascript']")).toBeNull();
    expect(within(detail).getByTestId("folio-bet-look-branch").textContent).toBe("On the local branch folio/bet-b1");
  });

  it("names the local branch of a prototype without a pull request", async () => {
    bets = [betOf("b1", "prototype", { prototype: prototyped(true) })];
    const detail = await openBet();
    expect(within(detail).getByTestId("folio-bet-look-branch").textContent).toBe("On the local branch folio/bet-b1");
  });

  it("shows a trial's measure, its counts so far and the day it ends, and counts a use", async () => {
    bets = [STAGED.trial()];
    const detail = await openBet();
    const trial = within(detail).getByTestId("folio-bet-trial");
    expect(trial.textContent).toContain("At least 5 uses you report within 14 days. Fixed since the trial started.");
    expect(within(trial).getByTestId("folio-bet-trial-counts").textContent).toMatch(/^2 of 5 so far · ends .+/);
    expect(within(detail).getAllByTestId("folio-bet-decided").map((line) => line.textContent?.split(" · ")[0])).toEqual([
      "Case written",
      "You chose to build a prototype",
      "You started the trial",
    ]);
    fireEvent.click(within(detail).getByTestId("folio-bet-use"));
    await waitFor(() => expect(sent("/bets/b1/uses")).toHaveLength(1));
    await waitFor(() => expect(within(screen.getByTestId("folio-bet-trial-counts")).getByText(/^3 of 5 so far/)).toBeTruthy());
  });

  it("takes a use only while a trial measured by reported uses runs", async () => {
    const ran = STAGED.trial();
    // Its days are over: the use no longer counts, so it is not offered.
    bets = [{ ...ran, trial: { run: "r9", landed_ms: start - 15 * DAY, deadline_ms: start - DAY } }];
    let detail = await openBet();
    expect(within(detail).queryByTestId("folio-bet-use")).toBeNull();
    expect(within(detail).queryByTestId("folio-bet-decision")).toBeNull();
    cleanup();
    // Measured by references in the code: nothing for the person to report.
    bets = [{ ...ran, measure: { kind: "references", at_least: 3, days: 14, name: "board_merge" } }];
    detail = await openBet();
    expect(within(detail).queryByTestId("folio-bet-use")).toBeNull();
    cleanup();
    // Its change has not landed yet: nothing to use.
    bets = [{ ...ran, trial: { run: "r9", landed_ms: 0, deadline_ms: 0 } }];
    detail = await openBet();
    expect(within(detail).queryByTestId("folio-bet-use")).toBeNull();
  });

  it("ends a trial on the person's word: one that landed goes to its removal", async () => {
    bets = [STAGED.trial()];
    const detail = await openBet();
    fireEvent.click(within(detail).getByTestId("folio-bet-end"));
    await waitFor(() => expect(sent("/bets/b1/end")).toHaveLength(1));
    expect(sent("/bets/b1/end")[0].body).toEqual({});
    await waitFor(() => expect(screen.getByTestId("folio-bet").dataset.stage).toBe("removing"));
    expect(screen.getByTestId("folio-bet-restore")).toBeTruthy();
  });

  it("says a trial the person ended before it landed stopped, in words", async () => {
    bets = [{ ...STAGED.trial(), trial: { run: "", landed_ms: 0, deadline_ms: 0 } }];
    const detail = await openBet();
    fireEvent.click(within(detail).getByTestId("folio-bet-end"));
    const ended = await screen.findByTestId("folio-bet-result-text");
    expect(ended.textContent).toBe("Stopped: you ended the trial before it landed.");
    expect(screen.getByTestId("folio-bet").dataset.stage).toBe("shelved");
    expect(within(screen.getByTestId("folio-bet-stage")).getAllByTestId("folio-bet-decided").map((line) => line.textContent?.split(" · ")[0])).toContain(
      "You ended the trial",
    );
    expect(rawKeys()).toEqual([]);
  });

  it("says why ending a trial was refused while it is built", async () => {
    bets = [STAGED.trial()];
    failing = { "/bets/b1/end": [409, "bet_trial_running"] };
    const detail = await openBet();
    fireEvent.click(within(detail).getByTestId("folio-bet-end"));
    expect((await within(detail).findByTestId("folio-bet-error")).textContent).toBe(
      "The trial is being built or waits in review. Stop or reject that run first.",
    );
  });

  it("says a removal waits for the person and takes it back on their word", async () => {
    bets = [STAGED.removing()];
    const detail = await openBet();
    expect(within(detail).getByTestId("folio-bet-removal-waits").textContent).toBe("The removal failed twice. It waits for you.");
    fireEvent.click(within(detail).getByTestId("folio-bet-restore"));
    await waitFor(() => expect(sent("/bets/b1/restore")).toHaveLength(1));
  });

  it("says how a measured bet ended, in counts", async () => {
    bets = [STAGED.removed()];
    const detail = await openEnded();
    expect(within(detail).getByTestId("folio-bet-result-text").textContent).toBe("Removed: it reached 1 of 5 within 14 days.");
  });
});

describe("the refused candidates", () => {
  const limit = "No change may need a server of our own.";

  it("stand folded under 'Refused', each with the limit it crossed", async () => {
    rounds = ROUND([
      candidateOf("o1", "refused", { reason: { code: "limit", limit, limits: [limit], why: "It needs a hosted relay.", final: true }, reshaped_from: "o0" }),
      candidateOf("o2", "passed"),
    ]);
    renderView();
    const section = await screen.findByTestId("folio-group-refused");
    expect(rowsOf(section)).toHaveLength(0);
    const toggle = within(section).getByTestId("folio-unfold");
    expect(toggle.textContent).toBe("Show");
    expect(within(section).queryByTestId("folio-view-all")).toBeNull();
    fireEvent.click(toggle);
    const rows = rowsOf(section);
    expect(rows.map(titleOf)).toEqual(["Candidate o1"]);
    expect(metaOf(rows[0])).toMatch(/^Crosses: No change may need a server of our own\. · created /);
    expect(toggle.textContent).toBe("Hide");

    fireEvent.click(rows[0]);
    const detail = await screen.findByTestId("folio-refused");
    expect(within(detail).getAllByTestId("folio-refused-limit").map((item) => item.textContent)).toEqual([limit]);
    expect(within(detail).getByTestId("folio-refused-final").textContent).toBe("Reshaped once and refused again: final.");
    expect(detail.textContent).toContain("It needs a hosted relay.");
    expect(rawKeys()).toEqual([]);
  });

  it("hold only what a hard limit of the charter refused, never another refusal of the round", async () => {
    const principle = "Keep every board readable offline.";
    rounds = ROUND([
      refusedOf("o1", limit, { at_ms: start - 3 * MINUTE }),
      // The move turns a principle around that the charter holds as a hard limit.
      candidateOf("o2", "refused", { move: "invert", reason: { code: "invert_limit", limit: principle }, at_ms: start - 4 * MINUTE }),
      // Refused by the evidence rule of its source or move: not the charter's refusal.
      candidateOf("o3", "refused", { reason: { code: "need_not_person", refs: ["x1"] } }),
      candidateOf("o4", "refused", { source: "outside", reason: { code: "outside_no_source" } }),
      candidateOf("o5", "refused", { move: "invert", reason: { code: "invert_no_principle" } }),
      // No limit named as crossed: unjudged, never shown as crossing one.
      candidateOf("o6", "refused", { reason: { code: "unjudged", unanswered: [limit], final: true } }),
      candidateOf("o7", "duplicate", { reason: { code: "duplicate", distance: 0.1 } }),
      candidateOf("o8", "chosen"),
      candidateOf("o9", "passed"),
    ]);
    renderView();
    const section = await screen.findByTestId("folio-group-refused");
    fireEvent.click(within(section).getByTestId("folio-unfold"));
    const rows = rowsOf(section);
    expect(rows.map(titleOf)).toEqual(["Candidate o1", "Candidate o2"]);
    expect(metaOf(rows[0])).toMatch(/^Crosses: No change may need a server of our own\. · created /);
    expect(metaOf(rows[1])).toMatch(/^Crosses: Keep every board readable offline\. · created /);

    fireEvent.click(rows[1]);
    const detail = await screen.findByTestId("folio-refused");
    expect(within(detail).getAllByTestId("folio-refused-limit").map((item) => item.textContent)).toEqual([principle]);
    expect(within(detail).getByTestId("folio-refused-invert").textContent).toBe("Its move turns this hard limit around.");
    expect(within(detail).queryByTestId("folio-refused-final")).toBeNull();
  });

  it("say how each refusal stands, true to how the round ended it", async () => {
    rounds = ROUND([
      // Reshaped once and refused again: final.
      refusedOf("o1", limit, { reshaped_from: "o0", at_ms: start - 2 * MINUTE }, { final: true }),
      // Its reshaping did not come back: the refusal stands, it was never reshaped.
      refusedOf("o2", limit, { at_ms: start - 3 * MINUTE }, { final: true }),
      // Reshaped into a new version, which was judged on its own.
      refusedOf("o3", limit, { at_ms: start - 4 * MINUTE }, { reshaped_into: "o9" }),
    ]);
    renderView();
    const said: string[] = [];
    for (const id of ["o1", "o2", "o3"]) {
      const section = await screen.findByTestId("folio-group-refused");
      if (rowsOf(section).length === 0) fireEvent.click(within(section).getByTestId("folio-unfold"));
      fireEvent.click(rowsOf(screen.getByTestId("folio-group-refused")).find((row) => titleOf(row) === `Candidate ${id}`)!);
      const detail = await screen.findByTestId("folio-refused");
      said.push(within(detail).getByTestId("folio-refused-final").textContent ?? "");
      fireEvent.click(screen.getByTestId("folio-back"));
    }
    expect(said).toEqual([
      "Reshaped once and refused again: final.",
      "No reshaped version came back: the refusal stands.",
      "Reshaped once: the new version was judged on its own.",
    ]);
  });

  it("show six, newest first, then all of them on 'View all'", async () => {
    rounds = ROUND(Array.from({ length: 8 }, (_, i) => refusedOf(`o${i + 1}`, limit, { at_ms: start - (i + 1) * MINUTE })).reverse());
    renderView();
    const section = await screen.findByTestId("folio-group-refused");
    fireEvent.click(within(section).getByTestId("folio-unfold"));
    expect(rowsOf(section).map(titleOf)).toEqual(["o1", "o2", "o3", "o4", "o5", "o6"].map((id) => `Candidate ${id}`));
    const more = within(section).getByTestId("folio-view-all");
    expect(more.textContent).toBe("View all");
    fireEvent.click(more);
    expect(rowsOf(section)).toHaveLength(8);
    expect(more.textContent).toBe("Show fewer");
    fireEvent.click(within(section).getByTestId("folio-unfold"));
    expect(rowsOf(section)).toHaveLength(0);
    expect(within(section).queryByTestId("folio-view-all")).toBeNull();
  });

  it("stand even on a backend without bets, as the round names them", async () => {
    bets = null;
    rounds = ROUND([candidateOf("o1", "refused", { reason: { code: "limit", limit, limits: [limit], why: "", final: false } })]);
    renderView();
    expect(await screen.findByTestId("folio-group-refused")).toBeTruthy();
    expect(group("bets")).toBeNull();
  });
});

describe("the split of self-started work", () => {
  it("is one control in the project's head that reads the three shares, never a percentage", async () => {
    renderView();
    const control = await screen.findByTestId("folio-shares-open");
    expect(control.textContent).toContain("70 · 20 · 10");
    expect(control.getAttribute("title")).toBe("Split of the work Folio starts itself: Upkeep 70 of 100, Improvement 20 of 100, Bets 10 of 100");
    expect(document.body.textContent).not.toContain("%");
  });

  it("saves three whole numbers that make 100, and says when they do not", async () => {
    renderView();
    fireEvent.click(await screen.findByTestId("folio-shares-open"));
    const form = await screen.findByTestId("folio-shares");
    expect(within(form).getByTestId("folio-share-starts-upkeep").textContent).toBe("7 of 10 starts in the last 30 days");
    const save = within(form).getByTestId("folio-shares-save") as HTMLButtonElement;
    const input = (kind: string) => within(form).getByTestId(`folio-share-input-${kind}`);
    // Unchanged: nothing to save.
    expect(save.disabled).toBe(true);
    fireEvent.change(input("upkeep"), { target: { value: "60" } });
    expect(within(form).getByTestId("folio-shares-sum").textContent).toBe("Makes 90 of 100");
    expect(save.disabled).toBe(true);
    fireEvent.change(input("improvement"), { target: { value: "2.5" } });
    expect(within(form).getByTestId("folio-shares-sum").textContent).toBe("Each share is a whole number from 0 to 100.");
    fireEvent.change(input("improvement"), { target: { value: "40" } });
    fireEvent.change(input("bets"), { target: { value: "0" } });
    expect(within(form).getByTestId("folio-shares-no-discovery").textContent).toBe("With bets at 0, Folio looks for no new capabilities.");
    expect(save.disabled).toBe(false);
    expect(form.textContent).not.toContain("%");
    fireEvent.click(save);
    await waitFor(() => expect(sent("/projects/harbor-notes/shares")).toHaveLength(1));
    expect(sent("/projects/harbor-notes/shares")[0].body).toEqual({ upkeep: 60, improvement: 40, bets: 0 });
    await waitFor(() => expect(screen.queryByTestId("folio-shares")).toBeNull());
    await waitFor(() => expect(screen.getByTestId("folio-shares-open").textContent).toContain("60 · 40 · 0"));
  });

  it("says when too few starts were made to judge the split, and says nothing once there are enough", async () => {
    tooFew = true;
    renderView();
    fireEvent.click(await screen.findByTestId("folio-shares-open"));
    let form = await screen.findByTestId("folio-shares");
    expect(within(form).getByTestId("folio-shares-too-few").textContent).toBe("Too few starts to judge the split yet: 3 of 10 in 30 days.");
    expect(within(form).getByTestId("folio-share-starts-upkeep").textContent).toBe("2 of 3 starts in the last 30 days");
    cleanup();
    tooFew = false;
    renderView();
    fireEvent.click(await screen.findByTestId("folio-shares-open"));
    form = await screen.findByTestId("folio-shares");
    expect(within(form).queryByTestId("folio-shares-too-few")).toBeNull();
  });
});

describe("the capability map on the charter's page", () => {
  async function openMap(): Promise<HTMLElement> {
    renderView();
    fireEvent.click(await screen.findByTestId("folio-charter-open"));
    const page = await screen.findByTestId("folio-charter");
    const pill = within(page)
      .getAllByTestId("folio-charter-pill")
      .find((button) => button.textContent === "Can do")!;
    fireEvent.click(pill);
    return within(page).findByTestId("folio-capabilities");
  }

  it("lists what the project can do by area, the stale entries marked", async () => {
    map = MAP;
    const list = await openMap();
    // The "Can do" pill shows the map alone, and no field that would add a charter line out of sight.
    expect(screen.getByTestId("folio-charter-lists").querySelectorAll("section")).toHaveLength(0);
    expect(screen.queryByTestId("folio-charter-add-form")).toBeNull();
    const areas = within(list).getAllByTestId("folio-capability-area");
    expect(areas.map((area) => area.dataset.area)).toEqual(["sharing", "boards"]);
    const rows = within(list).getAllByTestId("folio-capability");
    expect(rows.map((row) => within(row).getByTestId("folio-capability-job").textContent)).toEqual([
      "Share a board with a colleague",
      "Export a board as Markdown",
      "Open a board offline",
    ]);
    expect(within(rows[0]).getByTestId("folio-capability-meta").textContent).toBe("found in 1 of 2 places");
    expect(rows[1].dataset.state).toBe("stale");
    expect(within(rows[1]).getByTestId("folio-capability-meta").textContent).toBe("no longer found in the code · worded by you · found in 0 of 1 places");
    expect(within(list).getByTestId("folio-capabilities-partial").textContent).toBe("The map is not complete yet: 4 of 6 parts sorted.");
    expect(rawKeys()).toEqual([]);
  });

  it("keeps the field for charter lines on every other pill", async () => {
    map = MAP;
    await openMap();
    const pills = within(screen.getByTestId("folio-charter")).getAllByTestId("folio-charter-pill");
    fireEvent.click(pills.find((button) => button.dataset.section === "all")!);
    expect(await screen.findByTestId("folio-charter-add-form")).toBeTruthy();
    fireEvent.click(pills.find((button) => button.dataset.section === "limits")!);
    expect(screen.getByTestId("folio-charter-add-form")).toBeTruthy();
  });

  it("ends each row in its time, the entry that changed last first in its area", async () => {
    map = timedMap();
    const list = await openMap();
    const rows = within(list).getAllByTestId("folio-capability");
    // Boards: c3 came onto the map an hour ago, c2 changed two hours ago.
    expect(rows.map((row) => row.dataset.id)).toEqual(["c1", "c3", "c2"]);
    expect(within(rows[0]).getByTestId("folio-capability-meta").textContent).toBe("found in 1 of 2 places · added 3 days ago");
    expect(within(rows[1]).getByTestId("folio-capability-meta").textContent).toBe("added 1 hour ago");
    expect(within(rows[2]).getByTestId("folio-capability-meta").textContent).toBe(
      "no longer found in the code · worded by you · found in 0 of 1 places · updated 2 hours ago",
    );
    expect(within(rows[2]).getByTestId("folio-capability-when").textContent).toBe(" · updated 2 hours ago");
  });

  it("asks once more before it takes an entry off the map for good", async () => {
    map = MAP;
    const list = await openMap();
    fireEvent.click(within(list).getAllByTestId("folio-capability")[0]);
    const detail = await screen.findByTestId("folio-capability-detail");
    fireEvent.click(within(detail).getByTestId("folio-capability-remove"));
    const ask = within(detail).getByTestId("folio-capability-remove-ask");
    expect(ask.textContent).toContain("Take this off the map for good? Later rounds will not find it again, and it cannot be put back.");
    // One click alone takes nothing off.
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(0);
    fireEvent.click(within(detail).getByTestId("folio-capability-keep"));
    expect(within(detail).queryByTestId("folio-capability-remove-ask")).toBeNull();
    expect(within(detail).getByTestId("folio-capability-remove")).toBeTruthy();
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(0);
    expect(rawKeys()).toEqual([]);
  });

  it("takes the person's words for an entry, and takes an entry off the map", async () => {
    map = MAP;
    const list = await openMap();
    fireEvent.click(within(list).getAllByTestId("folio-capability")[0]);
    const detail = await screen.findByTestId("folio-capability-detail");
    expect(within(detail).getByTestId("folio-capability-evidence").textContent).toContain("server/share.py · /boards/{id}/share");
    fireEvent.click(within(detail).getByTestId("folio-capability-edit"));
    fireEvent.change(within(detail).getByTestId("folio-capability-edit-job"), { target: { value: "Share one board with a teammate" } });
    fireEvent.click(within(detail).getByTestId("folio-capability-save"));
    await waitFor(() => expect(sent("/capabilities/c1")).toHaveLength(1));
    expect(sent("/capabilities/c1")[0]).toMatchObject({ method: "PUT", body: { job: "Share one board with a teammate", area: "sharing" } });
    await waitFor(() => expect(within(detail).getByTestId("folio-capability-detail-job").textContent).toBe("Share one board with a teammate"));

    fireEvent.click(within(detail).getByTestId("folio-capability-remove"));
    fireEvent.click(within(detail).getByTestId("folio-capability-remove-confirm"));
    await waitFor(() => expect(calls.filter((c) => c.method === "DELETE" && c.url.endsWith("/capabilities/c1"))).toHaveLength(1));
    await waitFor(() => expect(screen.queryByTestId("folio-capability-detail")).toBeNull());
    await waitFor(() =>
      expect(within(screen.getByTestId("folio-capabilities")).getAllByTestId("folio-capability").map((row) => row.dataset.id)).toEqual(["c2", "c3"]),
    );
  });

  it("says in words why an edit was refused", async () => {
    map = MAP;
    failing = { "/capabilities/c1": [409, "capability_needs_job"] };
    const list = await openMap();
    fireEvent.click(within(list).getAllByTestId("folio-capability")[0]);
    const detail = await screen.findByTestId("folio-capability-detail");
    fireEvent.click(within(detail).getByTestId("folio-capability-edit"));
    fireEvent.change(within(detail).getByTestId("folio-capability-edit-area"), { target: { value: "teams" } });
    fireEvent.click(within(detail).getByTestId("folio-capability-save"));
    expect((await within(detail).findByTestId("folio-capability-error")).textContent).toBe("Say in one sentence what a user can get done.");
  });
});

describe("every locale", () => {
  it.each(["de", "es", "pt", "zh"] as const)("has words for a bet, the refused and the split in %s", async (lang) => {
    setUiLanguage(lang);
    // The catalog is in before the page draws, as Charter.test.tsx does: no race with its loading.
    await loadLocaleChunk("folio");
    rounds = ROUND([candidateOf("o1", "refused", { reason: { code: "limit", limit: "x", limits: ["x"], why: "", final: true } })]);
    bets = [STAGED.trial(), betOf("b2", "case", { created_ms: start - MINUTE })];
    map = MAP;
    const section = await betsSection();
    fireEvent.click(within(await screen.findByTestId("folio-group-refused")).getByTestId("folio-unfold"));
    expect(rowsOf(screen.getByTestId("folio-group-refused"))).toHaveLength(1);
    fireEvent.click(screen.getByTestId("folio-shares-open"));
    await screen.findByTestId("folio-shares");
    expect(rawKeys()).toEqual([]);
    expect(document.body.textContent).not.toContain("%");
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    await waitFor(() => expect(screen.queryByTestId("folio-shares")).toBeNull());
    fireEvent.click(rowsOf(section)[1]);
    const detail = await screen.findByTestId("folio-bet");
    expect(detail.dataset.stage).toBe("trial");
    await within(detail).findByTestId("folio-bet-nearest-entry");
    expect(rawKeys()).toEqual([]);
    expect(document.body.textContent).not.toContain("%");
  });
});
