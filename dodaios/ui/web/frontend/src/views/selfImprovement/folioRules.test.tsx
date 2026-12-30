/**
 * Folio's own rules on the Self-improvement page, a plain list: the rules in effect
 * against the fixed rule in counts ("x of n", never points), "not certain yet" while the
 * range includes zero, too few decisions said to be too few, the guardrail when it fell
 * as a count; every value of them once, the newest first, six rows and the rest behind
 * "View all", opening its case file where it can be taken back and locked; a candidate
 * that waits and is never applied; a value with no effect in this version said so, in the
 * page's own words; the same on a page with measured work; never again under "In effect",
 * also while Folio is not running; and no section at all while there is nothing to tell.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { SelfImprovementView } from "@/views/SelfImprovementView";
import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import { folioValue } from "@/views/selfImprovement/folioRules";
import type { FolioCounts, FolioMeasure, FolioRules, LearnedChange, Measurement, SelfImprovementOverview } from "@/lib/selfImprovementApi";

const NOW = Date.now();
const DAY = 86_400_000;

function counts(overrides: Partial<FolioCounts> = {}): FolioCounts {
  return {
    decisions: 24,
    learned: { agree: 12, clean: 9 },
    fixed: { agree: 10, clean: 6 },
    mastered: { learned: 0, fixed: 0, of: 26 },
    need: 20,
    too_few: false,
    ...overrides,
  };
}

const ADMITTED: Measurement = {
  ts_ms: NOW - 2 * DAY,
  step: "admit",
  verdict: "accept",
  split: "gate",
  reason: "better than the policy in effect on 24 decisions drawn by lot (9 against 6)",
  domain: "folio",
  diff: 0.125,
  low: 0.02,
  high: 0.23,
  n: 24,
  cost_diff: 0,
  counts: counts(),
};

function learned(overrides: Partial<LearnedChange> = {}): LearnedChange {
  return {
    id: "f1",
    surface: "folio_policy",
    target: "cell.mastered_span",
    state: "trial",
    author: "folio-learner",
    reason: "on the practice decisions its runs ended clean 3 more times",
    since_ms: NOW - 2 * DAY,
    before: 5,
    after: 4,
    default: 5,
    doc: "Over how many of its last settled runs a kind of work is called mastered.",
    admitted: ADMITTED,
    last_check: null,
    lockable: true,
    locked: false,
    ...overrides,
  };
}

const STANDINGS = ["new", "losing", "due", "learning", "mastered", "flat"];

function rules(overrides: Partial<FolioRules> = {}, measure: Partial<FolioMeasure> = {}): FolioRules {
  return {
    settings: [
      { name: "choice.standings", value: STANDINGS, default: STANDINGS, unit: "order", learned: false, replayed: true, low: null, high: null },
      { name: "cell.mastered_span", value: 4, default: 5, unit: "runs", learned: true, replayed: true, low: 3, high: 5 },
      { name: "rest.days", value: 14, default: 14, unit: "days", learned: false, replayed: false, low: 3, high: 30 },
    ],
    changes: [{ id: "f1", target: "cell.mastered_span", state: "trial", before: 5, after: 4, default: 5, since_ms: NOW - 2 * DAY, locked: false }],
    learned_differs: true,
    measure: { ...counts({ decisions: 30, learned: { agree: 14, clean: 7 }, fixed: { agree: 12, clean: 6 } }), low: -0.1, high: 0.2, certain: false, learned_differs: true, ...measure },
    log: { decisions: 61, lot: 33 },
    last_round_ms: NOW - 3 * 3_600_000,
    round_ms: 72_000_000,
    ...overrides,
  };
}

function overview(stack: LearnedChange[], folio: FolioRules | null, candidates: LearnedChange[] = []): SelfImprovementOverview {
  return {
    status: { app: "5.7.0", paused: false, readonly: false, last_night_ms: NOW - DAY, next_night_ms: NOW + DAY, decides_on: ["made"], own_tasks: true },
    limits: { idle_after_s: 900, every_s: 72_000, budget_share: 0.2, max_model_calls: 8 },
    domains: [
      { domain: "recall", tasks: { practice: 0, select: 0, guard: 0, sealed: 0 }, tasks_total: 0, all_tasks: {}, measured: false, point: null },
    ],
    series: [],
    stack,
    candidates,
    nights: [],
    resting: [],
    locks: [],
    folio_policy: folio,
    now_ms: NOW,
  };
}

function installFetch(start: SelfImprovementOverview) {
  const calls: { url: string; method: string; body: string }[] = [];
  let current = start;
  (globalThis as unknown as { fetch: typeof fetch }).fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    calls.push({ url, method, body: String(init?.body ?? "") });
    if (method === "GET" && url === "/api/self-improvement") {
      const payload = current;
      return { ok: true, status: 200, json: async () => payload } as Response;
    }
    const undo = /^\/api\/self-improvement\/changes\/([^/]+)\/undo$/.exec(url);
    if (method === "POST" && undo) {
      current = { ...current, stack: current.stack.filter((c) => c.id !== undo[1]) };
      return { ok: true, status: 200, json: async () => ({ ok: true, reverted: [undo[1]] }) } as Response;
    }
    if (method === "POST" && url === "/api/self-improvement/locks") {
      current = { ...current, stack: current.stack.map((c) => ({ ...c, locked: true })) };
      return { ok: true, status: 200, json: async () => ({ ok: true, locked: true, changed: true }) } as Response;
    }
    return { ok: false, status: 404, json: async () => ({ detail: "nope" }) } as Response;
  }) as unknown as typeof fetch;
  return calls;
}

function renderView() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <SelfImprovementView />
    </QueryClientProvider>,
  );
}

describe("Folio's own rules on the Self-improvement page", () => {
  beforeEach(async () => {
    setUiLanguage("en");
    await loadLocaleChunk("self_improvement");
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("shows the rules in effect against the fixed rule in counts as one row, not certain yet while the range includes zero", async () => {
    installFetch(overview([learned()], rules()));
    renderView();
    const measure = await screen.findByTestId("si-folio-measure");
    expect(measure.dataset.state).toBe("unclear");
    expect(within(measure).getByTestId("si-folio-measure-meta").textContent).toBe(
      "not certain yet · merged as built in 7 of 30 decisions drawn by lot, the fixed rule in 6 of 30 · 3 hours ago",
    );
    expect(measure.textContent).not.toMatch(/points|%/);

    // A list: no explanatory paragraph above it, no line under a row but its facts.
    const section = screen.getByTestId("shelf-si-folio");
    expect(section.querySelector("p.leading-relaxed")).toBeNull();
    expect(within(section).queryByTestId("si-folio-intro")).toBeNull();
    expect(section.textContent).not.toContain("it decides nothing");

    const rows = within(section).getAllByTestId("si-folio-change");
    expect(rows).toHaveLength(1);
    expect(rows[0].dataset.state).toBe("trial");
    expect(rows[0].textContent).toContain("Last runs a kind of work is judged mastered over");
    expect(within(rows[0]).getByTestId("si-folio-change-meta").textContent).toBe("On trial · 4 · 2 days ago");

    // The counts and the log are in the rules' own detail; nothing is said beyond them.
    fireEvent.click(measure);
    const detail = await screen.findByTestId("si-folio-detail");
    expect(within(detail).getByTestId("si-folio-counts").textContent).toBe(
      "merged as built in 7 of 30 decisions drawn by lot, the fixed rule in 6 of 30",
    );
    expect(detail.textContent).toContain("not certain yet");
    expect(within(detail).getByTestId("si-folio-log").textContent).toContain("61 decisions, 33 of them drawn by lot");
    expect(within(detail).queryByTestId("si-folio-guard")).toBeNull();
    expect(detail.textContent).not.toMatch(/predicted|calibration|%/i);
  });

  it("lists a learned value once, in its own section, and takes it back and locks it from its case file", async () => {
    const calls = installFetch(overview([learned()], rules()));
    renderView();
    const [row] = await screen.findAllByTestId("si-folio-change");
    // Not again under "In effect": one change, one row.
    expect(screen.queryAllByTestId("si-change-row")).toHaveLength(0);
    expect(screen.getAllByText("Last runs a kind of work is judged mastered over")).toHaveLength(1);

    fireEvent.click(row);
    const detail = await screen.findByTestId("si-change-detail");
    expect(within(detail).getByTestId("si-detail-values").textContent).toBe("5 → 4");
    expect(detail.textContent).toContain("As shipped: 5");
    expect(within(detail).getByTestId("si-detail-folio-admitted").textContent).toBe(
      "merged as built in 9 of 24 decisions drawn by lot, the fixed rule in 6 of 24, better than the fixed rule",
    );
    expect(detail.textContent).toContain("Replayed on 24 decisions drawn by lot from the half the learner never sees");
    expect(detail.textContent).toContain("against the fixed rule and against the rules without it");
    expect(detail.textContent).toContain("Folio's rule learner");

    fireEvent.click(within(detail).getByTestId("si-detail-lock"));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/self-improvement/locks")).toBe(true));
    const lock = calls.find((c) => c.url === "/api/self-improvement/locks");
    expect(JSON.parse(lock?.body ?? "{}")).toEqual({ surface: "folio_policy", target: "cell.mastered_span" });

    fireEvent.click(within(await screen.findByTestId("si-change-detail")).getByTestId("si-detail-undo"));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/self-improvement/changes/f1/undo")).toBe(true));
  });

  it("lists the values the newest first, a locked one with its mark, and says a locked trial is not moved by measurement", async () => {
    const swapped = ["new", "losing", "learning", "due", "mastered", "flat"];
    const older = learned({ id: "f0", target: "choice.standings", state: "live", before: STANDINGS, after: swapped, default: STANDINGS, since_ms: NOW - 5 * DAY, locked: true });
    const newer = learned({ locked: true });
    installFetch(
      overview(
        [older, newer],
        rules({
          changes: [
            { id: "f0", target: "choice.standings", state: "live", before: STANDINGS, after: swapped, default: STANDINGS, since_ms: NOW - 5 * DAY, locked: true },
            { id: "f1", target: "cell.mastered_span", state: "trial", before: 5, after: 4, default: 5, since_ms: NOW - 2 * DAY, locked: true },
          ],
        }),
      ),
    );
    renderView();
    const rows = await screen.findAllByTestId("si-folio-change");
    expect(rows.map((r) => r.dataset.changeId)).toEqual(["f1", "f0"]);
    expect(within(rows[1]).getByTestId("si-folio-change-meta").textContent).toBe(
      "Kept · new work, then losing ground, then still being learned, then due again, then mastered, then flat · 5 days ago",
    );
    expect(rows.every((r) => r.dataset.locked === "true")).toBe(true);

    fireEvent.click(rows[0]);
    const detail = await screen.findByTestId("si-change-detail");
    expect(detail.textContent).toContain("Locked: it stays as it is, neither kept nor taken back by measurement");
    expect(detail.textContent).not.toContain("taken back by itself");
  });

  it("says when Folio runs on the fixed rule, and lists a candidate that waits and is never applied", async () => {
    const waiting = learned({ id: "f2", state: "proposed", admitted: null, since_ms: NOW - DAY, lockable: true });
    installFetch(
      overview(
        [],
        rules(
          {
            settings: rules().settings.map((s) => ({ ...s, learned: false, value: s.default })),
            changes: [{ id: "f2", target: "cell.mastered_span", state: "proposed", before: null, after: 4, default: 5, since_ms: NOW - DAY, locked: false }],
            learned_differs: false,
            measure: null,
            last_round_ms: 0,
          },
        ),
        [waiting],
      ),
    );
    renderView();
    const measure = await screen.findByTestId("si-folio-measure");
    expect(measure.dataset.state).toBe("fixed");
    expect(within(measure).getByTestId("si-folio-measure-meta").textContent).toBe(
      "the fixed rule in effect · 61 decisions, 33 of them drawn by lot · the learner has not looked yet",
    );
    // The candidate is listed here, once, and not under "Waiting to be measured".
    expect(screen.queryAllByTestId("si-change-row")).toHaveLength(0);
    const [row] = screen.getAllByTestId("si-folio-change");
    expect(row.dataset.state).toBe("proposed");
    expect(within(row).getByTestId("si-folio-change-meta").textContent).toBe("Waiting · 4 · yesterday");

    fireEvent.click(row);
    const detail = await screen.findByTestId("si-change-detail");
    expect(within(detail).getByTestId("si-detail-folio-waiting").textContent).toContain("waits for decisions drawn by lot to tell");
    // Not in effect, so it never says since when it is.
    expect(detail.textContent).toContain("Proposed: ");
    expect(detail.textContent).not.toContain("In effect since");
    expect(within(detail).queryByTestId("si-detail-undo")).toBeNull();

    fireEvent.click(within(detail).getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByTestId("si-folio-measure"));
    const rulesDetail = await screen.findByTestId("si-folio-detail");
    expect(within(rulesDetail).getByTestId("si-folio-fixed").textContent).toBe("Folio runs on the fixed rule: no learned value is in effect.");
    expect(within(rulesDetail).getByTestId("si-folio-log").textContent).toContain("the learner has not looked yet");
  });

  it("says too few, and when the guardrail fell says it in counts, never that the rules are better", async () => {
    const gaming: Measurement = {
      ...ADMITTED,
      step: "settle",
      verdict: "reject",
      low: 0.05,
      high: 0.4,
      counts: counts({ mastered: { learned: 40, fixed: 0, of: 40 } }),
    };
    installFetch(
      overview([learned({ last_check: gaming })], rules({}, { ...counts({ decisions: 8, too_few: true }), low: -1, high: 1, certain: false, learned_differs: true })),
    );
    renderView();
    const measure = await screen.findByTestId("si-folio-measure");
    expect(measure.dataset.state).toBe("too_few");
    expect(within(measure).getByTestId("si-folio-measure-meta").textContent).toBe(
      "too few decisions drawn by lot to tell: 8 of 20 · 3 hours ago",
    );

    fireEvent.click(screen.getByTestId("si-folio-change"));
    const detail = await screen.findByTestId("si-change-detail");
    expect(detail.textContent).toContain(
      "Would start work the fixed rule counts as mastered in 40 of 40 decisions drawn by lot, the fixed rule in 0 of 40.",
    );
    cleanup();

    // The rules in effect would start mastered work more often: certain and ahead in counts,
    // and still the row and the detail say only that, in counts, and nothing says better or
    // that rules still in effect were turned down.
    installFetch(
      overview(
        [learned()],
        rules({}, { ...counts({ decisions: 44, learned: { agree: 20, clean: 17 }, fixed: { agree: 20, clean: 12 }, mastered: { learned: 6, fixed: 1, of: 44 } }), low: 0.02, high: 0.3, certain: true, learned_differs: true }),
      ),
    );
    renderView();
    const guarded = await screen.findByTestId("si-folio-measure");
    expect(guarded.dataset.state).toBe("guard");
    expect(within(guarded).getByTestId("si-folio-measure-meta").textContent).toBe(
      "starts mastered work in 6 of 44 decisions, the fixed rule in 1 of 44 · 3 hours ago",
    );
    fireEvent.click(guarded);
    const rulesDetail = await screen.findByTestId("si-folio-detail");
    expect(within(rulesDetail).getByTestId("si-folio-guard").textContent).toBe(
      "Would start work the fixed rule counts as mastered in 6 of 44 decisions drawn by lot, the fixed rule in 1 of 44.",
    );
    expect(rulesDetail.textContent).not.toContain("better than the fixed rule");
    expect(screen.getByTestId("self-improvement-view").textContent).not.toMatch(/turned down|\d+ times/);
  });

  it("says a value has no effect in this version, and why, in the page's own words", async () => {
    const outside = { code: "outside", fields: { low: 3, high: 5, step: 1 } };
    const beside = { code: "beside", fields: { together: [{ name: "cell.mastered_clean", value: 4 }] } };
    const why = "cell.mastered_span must be 3 to 5, not 11";
    installFetch(
      overview(
        [learned({ state: "live", after: 11 })],
        rules({
          changes: [{ id: "f1", target: "cell.mastered_span", state: "live", before: 5, after: 11, default: 5, since_ms: NOW - 2 * DAY, locked: false, rests: outside }],
          resting: [
            { name: "cell.mastered_span", value: 11, status: "dormant", why, ...outside },
            { name: "choice.sources", value: ["scout", "forum"], status: "dormant", why: "choice.sources orders ['issue']", code: "order", fields: {} },
            { name: "cell.progress_span", value: 3, status: "dormant", why: "mastered needs more", ...beside },
          ],
        }),
      ),
    );
    renderView();
    const [row] = await screen.findAllByTestId("si-folio-change");
    expect(row.dataset.state).toBe("resting");
    expect(within(row).getByTestId("si-folio-change-meta").textContent).toBe("no effect in this version · 11 · 2 days ago");
    fireEvent.click(row);
    const rests = await screen.findByTestId("si-detail-folio-rests");
    expect(rests.textContent).toBe("This version allows 3 to 5.");
    expect(screen.getByTestId("si-change-detail").textContent).toContain("No effect in this version");
    fireEvent.click(within(screen.getByTestId("si-change-detail")).getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByTestId("si-folio-measure"));
    const entries = (await screen.findAllByTestId("si-folio-resting-entry")).map((e) => e.textContent);
    expect(entries).toEqual([
      "Last runs a kind of work is judged mastered overThis version allows 3 to 5.",
      "Whose proposals start first among equal workThis version orders other names.",
      "Newest runs learning progress comparesIt cannot stand beside these values: Of those, runs that must have merged as built (4).",
    ]);
    // The kernel's own words, with their Python lists, are never shown.
    expect(screen.getByTestId("si-folio-detail").textContent).not.toMatch(/must be|\[|orders \[/);
  });

  it("leaves the section out while there is nothing to tell, and without Folio", async () => {
    installFetch(
      overview(
        [],
        rules({ changes: [], resting: [], learned_differs: false, log: { decisions: 120, lot: 24 } }, { learned_differs: false }),
      ),
    );
    renderView();
    await screen.findByTestId("self-improvement-view");
    await waitFor(() => expect(screen.queryByTestId("si-sheet")).toBeNull());
    expect(screen.queryByTestId("shelf-si-folio")).toBeNull();
    cleanup();

    // Folio's rules could not be read at all (no section): its value in effect is listed
    // under "In effect" like any other, in its own words, never hidden behind "as shipped".
    installFetch(overview([learned({ state: "live", last_check: { ...ADMITTED, step: "settle", split: "recheck", n: 40 } })], null));
    renderView();
    const [row] = await screen.findAllByTestId("si-change-row");
    expect(screen.queryByTestId("si-empty")).toBeNull();
    expect(row.dataset.surface).toBe("folio_policy");
    expect(row.textContent).toContain("Last runs a kind of work is judged mastered over");
    expect(row.textContent).toContain("5 → 4");
    expect(row.textContent).toContain("held again on 40 decisions drawn by lot");
    expect(row.textContent).toContain("merged as built in 9 of 24 decisions drawn by lot, the fixed rule in 6 of 24");
    expect(row.textContent).not.toMatch(/tasks|points/);
    expect(screen.getByTestId("si-stack-kinds").textContent).toContain("values of Folio's own rules");
    expect(screen.queryByTestId("si-stack-none")).toBeNull();
    expect(screen.queryByTestId("shelf-si-folio")).toBeNull();
  });

  it("while Folio is not running lists its values in their own section only, and says nothing measures them", async () => {
    installFetch(overview([learned({ state: "live" })], rules({ running: false, measure: null, last_round_ms: 0, changes: [{ ...rules().changes[0], state: "live" }] })));
    renderView();
    const measure = await screen.findByTestId("si-folio-measure");
    expect(measure.dataset.state).toBe("stopped");
    expect(within(measure).getByTestId("si-folio-measure-meta").textContent).toBe(
      "Folio is not running: nothing measures its rules until it runs · the learner has not looked yet",
    );
    expect(screen.queryAllByTestId("si-change-row")).toHaveLength(0);
    expect(screen.getAllByTestId("si-folio-change")).toHaveLength(1);
  });

  it("shows the section, and its case file with undo and lock, on a page that also has measured work", async () => {
    const page = overview([learned({ state: "live" })], rules({ changes: [{ ...rules().changes[0], state: "live" }] }));
    page.domains = [{ ...page.domains[0], tasks: { practice: 4, select: 4, guard: 2, sealed: 0 }, tasks_total: 10 }];
    const calls = installFetch(page);
    renderView();
    const section = await screen.findByTestId("shelf-si-folio");
    expect(screen.queryByTestId("si-empty")).toBeNull();
    // Only Folio's value is in effect: "In effect" never says every value is as shipped.
    expect(screen.getByTestId("si-stack-none").textContent).toBe(
      "Nothing else yet: what Folio learned for its own rules is listed under Folio's own rules.",
    );
    expect(screen.queryAllByTestId("si-change-row")).toHaveLength(0);
    fireEvent.click(within(section).getByTestId("si-folio-change"));
    const detail = await screen.findByTestId("si-change-detail");
    fireEvent.click(within(detail).getByTestId("si-detail-undo"));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/self-improvement/changes/f1/undo")).toBe(true));
  });

  it("marks rules clearly behind the fixed rule as worse, never better", async () => {
    installFetch(overview([learned({ locked: true })], rules({}, { low: -0.3, high: -0.05, certain: true })));
    renderView();
    const measure = await screen.findByTestId("si-folio-measure");
    expect(measure.dataset.state).toBe("worse");
    expect(within(measure).getByTestId("si-folio-measure-meta").textContent).toContain("worse than the fixed rule · merged as built in 7 of 30");
  });

  it("titles a lock on a value of Folio's rules by the value's own title in the page's language", async () => {
    const page = overview([learned()], rules());
    const doc = "Among equal kinds of work, whose proposal starts first.";
    page.locks = [{ surface: "folio_policy", target: "choice.sources", exists: false, set_ms: NOW - DAY, doc, title: doc, policy: null } as never];
    installFetch(page);
    renderView();
    const section = await screen.findByTestId("shelf-si-locks");
    expect(section.textContent).toContain("Whose proposals start first among equal work");
    expect(section.textContent).not.toContain(doc);
  });

  it("says when the rules in effect were not measured since a value was taken back", async () => {
    installFetch(overview([learned()], rules({ measure: null })));
    renderView();
    const measure = await screen.findByTestId("si-folio-measure");
    expect(measure.dataset.state).toBe("unmeasured");
    expect(within(measure).getByTestId("si-folio-measure-meta").textContent).toBe(
      "measured again at the next learning round · 3 hours ago",
    );
    fireEvent.click(measure);
    expect((await screen.findByTestId("si-folio-unmeasured")).textContent).toBe("measured again at the next learning round");
  });

  it("shows six rows and the rest behind View all", async () => {
    const many = Array.from({ length: 7 }, (_, n) => ({
      id: `v${n}`,
      target: "cell.mastered_span",
      state: "proposed",
      before: null,
      after: 4,
      default: 5,
      since_ms: NOW - (n + 1) * DAY,
      locked: false,
    }));
    installFetch(overview([], rules({ changes: many })));
    renderView();
    await screen.findByTestId("si-folio-measure");
    expect(screen.getAllByTestId("si-folio-change").map((r) => r.dataset.changeId)).toEqual(["v0", "v1", "v2", "v3", "v4"]);
    const all = screen.getByTestId("si-folio-view-all");
    expect(all.textContent).toBe("View all");
    fireEvent.click(all);
    expect(screen.getAllByTestId("si-folio-change")).toHaveLength(7);
    expect(screen.getByTestId("si-folio-view-all").textContent).toBe("View fewer");
  });

  it("words an order by its names, first one first", () => {
    const t = (key: string) =>
      ({
        "self_improvement.folio.then": ", then ",
        "self_improvement.folio.item.learning": "still being learned",
        "self_improvement.folio.item.due": "due again",
      })[key] ?? key;
    expect(folioValue(t, ["learning", "due"], "en")).toBe("still being learned, then due again");
    expect(folioValue(t, ["unknown"], "en")).toBe("unknown");
    expect(folioValue(t, 4, "en")).toBe("4");
  });

  it("with only a value of Folio's rules on trial, In effect never says every value is as shipped", async () => {
    const page = overview([learned()], rules());
    page.domains = [{ ...page.domains[0], tasks: { practice: 4, select: 4, guard: 2, sealed: 0 }, tasks_total: 10 }];
    installFetch(page);
    renderView();
    await screen.findByTestId("shelf-si-folio");
    expect(screen.getByTestId("si-stack-none").textContent).toBe(
      "Nothing else yet: what Folio learned for its own rules is listed under Folio's own rules.",
    );
  });

  it("a value's case file says what a value of Folio's rules is, what its last check replayed, and against what", async () => {
    const check: Measurement = {
      ...ADMITTED,
      step: "settle",
      split: "recheck",
      n: 40,
      low: -0.04,
      high: 0.3,
      counts: counts({ decisions: 40, against: "without", learned: { agree: 20, clean: 18 }, fixed: { agree: 20, clean: 14 } }),
    };
    installFetch(overview([learned({ state: "live", last_check: check })], rules({ changes: [{ ...rules().changes[0], state: "live" }] })));
    renderView();
    fireEvent.click(await screen.findByTestId("si-folio-change"));
    const detail = await screen.findByTestId("si-change-detail");
    expect(detail.textContent).toContain("One of the rules Folio picks its next work by");
    expect(detail.textContent).toContain("every round judges it again by what it adds");
    expect(within(detail).getByTestId("si-detail-folio-checked").textContent).toBe(
      "merged as built in 18 of 40 decisions drawn by lot, without it in 14 of 40, not certain yet",
    );
    expect(detail.textContent).toContain("Replayed on 40 decisions drawn by lot from the half the learner never sees, across the whole log");
    cleanup();

    const trial: Measurement = { ...ADMITTED, step: "settle", split: "trial", n: 30, counts: counts({ decisions: 30 }) };
    installFetch(overview([learned({ state: "live", last_check: trial })], rules({ changes: [{ ...rules().changes[0], state: "live" }] })));
    renderView();
    fireEvent.click(await screen.findByTestId("si-folio-change"));
    const kept = await screen.findByTestId("si-change-detail");
    expect(kept.textContent).toContain("Replayed on 30 decisions drawn by lot since it went in");
    expect(within(kept).getByTestId("si-detail-folio-checked").textContent).toContain("the fixed rule in 6 of 30, better than the fixed rule");
  });

  it("words a check against the rules without the value, and the guardrail against them", async () => {
    const { folioCertainty, folioCounts, folioGuard } = await import("@/views/selfImprovement/folioRules");
    const t = (key: string) =>
      ({
        "self_improvement.folio.counts": "{learned} of {n}, the fixed rule {fixed}",
        "self_improvement.folio.counts_without": "{learned} of {n}, without it {fixed}",
        "self_improvement.folio.range_worse": "worse than the fixed rule",
        "self_improvement.folio.range_worse_without": "worse than without it",
        "self_improvement.folio.range_unclear": "not certain yet",
        "self_improvement.folio.guard": "guard fixed {learned} {fixed} {of}",
        "self_improvement.folio.guard_without": "guard without {learned} {fixed} {of}",
      })[key] ?? key;
    const without = counts({ against: "without", mastered: { learned: 3, fixed: 1, of: 26 } });
    expect(folioCounts(t, without)).toBe("9 of 24, without it 6");
    expect(folioCertainty(t, without, -0.3, -0.1)).toBe("worse than without it");
    expect(folioCertainty(t, without, -0.3, 0.1)).toBe("not certain yet");
    expect(folioGuard(t, without)).toBe("guard without 3 1 26");
    const fixed = counts({ mastered: { learned: 3, fixed: 1, of: 26 } });
    expect([folioCounts(t, fixed), folioCertainty(t, fixed, -0.3, -0.1), folioGuard(t, fixed)]).toEqual([
      "9 of 24, the fixed rule 6",
      "worse than the fixed rule",
      "guard fixed 3 1 26",
    ]);
  });

  it("a locked value's row shows the lock mark", async () => {
    installFetch(overview([learned({ locked: true })], rules({ changes: [{ ...rules().changes[0], locked: true }] })));
    renderView();
    const [row] = await screen.findAllByTestId("si-folio-change");
    expect(within(row).queryByTestId("si-locked-mark")).not.toBeNull();
    cleanup();
    installFetch(overview([learned()], rules()));
    renderView();
    const [open] = await screen.findAllByTestId("si-folio-change");
    expect(within(open).queryByTestId("si-locked-mark")).toBeNull();
  });

  it("six values make seven rows with the rules' own: the sixth value is behind View all", async () => {
    const six = Array.from({ length: 6 }, (_, n) => ({
      id: `v${n}`,
      target: "cell.mastered_span",
      state: "proposed",
      before: null,
      after: 4,
      default: 5,
      since_ms: NOW - (n + 1) * DAY,
      locked: false,
    }));
    installFetch(overview([], rules({ changes: six })));
    renderView();
    await screen.findByTestId("si-folio-measure");
    expect(screen.getAllByTestId("si-folio-change")).toHaveLength(5);
    fireEvent.click(screen.getByTestId("si-folio-view-all"));
    expect(screen.getAllByTestId("si-folio-change")).toHaveLength(6);
    cleanup();
    installFetch(overview([], rules({ changes: six.slice(0, 5) })));
    renderView();
    await screen.findByTestId("si-folio-measure");
    expect(screen.getAllByTestId("si-folio-change")).toHaveLength(5);
    expect(screen.queryByTestId("si-folio-view-all")).toBeNull();
  });

  it("rules that start mastered work as often as the fixed rule are not marked as gaming", async () => {
    installFetch(
      overview(
        [learned()],
        rules({}, { ...counts({ decisions: 44, mastered: { learned: 3, fixed: 3, of: 44 } }), low: -0.1, high: 0.2, certain: false, learned_differs: true }),
      ),
    );
    renderView();
    const measure = await screen.findByTestId("si-folio-measure");
    expect(measure.dataset.state).toBe("unclear");
    expect(within(measure).getByTestId("si-folio-measure-meta").textContent).not.toContain("mastered");
  });

  it("says why a value off its steps, not a number or not a whole number rests, in the page's own words", async () => {
    const step = { code: "step", fields: { low: 0.5, high: 2, step: 0.25 } };
    installFetch(
      overview(
        [learned({ state: "live", target: "choice.doubt", before: 1, after: 1.1, default: 1 })],
        rules({
          changes: [{ id: "f1", target: "choice.doubt", state: "live", before: 1, after: 1.1, default: 1, since_ms: NOW - 2 * DAY, locked: false, rests: step }],
          resting: [
            { name: "choice.doubt", value: 1.1, status: "dormant", why: "moves in steps", ...step },
            { name: "choice.wait_weight", value: "much", status: "dormant", why: "a number", code: "number", fields: { low: 0.25, high: 2, step: 0.25 } },
            { name: "choice.try_first", value: 2.5, status: "dormant", why: "a whole number", code: "whole", fields: { low: 2, high: 5, step: 1 } },
          ],
        }),
      ),
    );
    renderView();
    fireEvent.click(await screen.findByTestId("si-folio-change"));
    expect((await screen.findByTestId("si-detail-folio-rests")).textContent).toBe("This version allows 0.5 to 2, in steps of 0.25.");
    fireEvent.click(within(screen.getByTestId("si-change-detail")).getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByTestId("si-folio-measure"));
    const entries = (await screen.findAllByTestId("si-folio-resting-entry")).map((e) => e.textContent);
    expect(entries).toEqual([
      "Weight few runs give work still being learnedThis version allows 0.5 to 2, in steps of 0.25.",
      "Weight work still being learned gains for every such waitThis version holds a number here.",
      "Runs every kind of work is tried before any is preferredThis version holds a whole number here.",
    ]);
  });
});
