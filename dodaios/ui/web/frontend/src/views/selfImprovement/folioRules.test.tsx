/**
 * Folio's own rules on the Self-improvement page: the rules in effect against the fixed
 * rule in counts ("x of n", never points), "not certain yet" while the range includes
 * zero, too few decisions said to be too few, a learned value that opens its case file
 * where it can be taken back and locked, and a candidate that waits and is never applied.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { SelfImprovementView } from "@/views/SelfImprovementView";
import { loadLocaleChunk, setUiLanguage } from "@/i18n";
import { folioValue } from "@/views/selfImprovement/folioRules";
import type { FolioCounts, FolioRules, LearnedChange, Measurement, SelfImprovementOverview } from "@/lib/selfImprovementApi";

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
    reason: "cell.mastered_span 5 -> 6: 9 against 6 of 24 decisions drawn by lot in the learner's half",
    since_ms: NOW - 2 * DAY,
    before: 5,
    after: 6,
    default: 5,
    doc: "Over how many of its last settled runs a kind of work is called mastered.",
    admitted: ADMITTED,
    last_check: null,
    lockable: true,
    locked: false,
    ...overrides,
  };
}

function rules(overrides: Partial<FolioRules> = {}, measure: Partial<FolioRules["measure"]> = {}): FolioRules {
  return {
    settings: [
      { name: "choice.order", value: ["fewest", "uncertain"], default: ["fewest", "uncertain"], unit: "order", learned: false, replayed: true, low: null, high: null },
      { name: "cell.mastered_span", value: 6, default: 5, unit: "runs", learned: true, replayed: true, low: 3, high: 10 },
      { name: "rest.days", value: 14, default: 14, unit: "days", learned: false, replayed: false, low: 3, high: 30 },
    ],
    changes: [{ id: "f1", target: "cell.mastered_span", state: "trial", before: 5, after: 6, default: 5, since_ms: NOW - 2 * DAY, locked: false }],
    measure: { ...counts({ decisions: 30, learned: { agree: 14, clean: 7 }, fixed: { agree: 12, clean: 6 } }), low: -0.1, high: 0.2, certain: false, learned_differs: true, ...measure },
    log: { decisions: 61, lot: 33 },
    calibration: { band: 1, before: { hit: 3, of: 5 }, after: { hit: 2, of: 2 } },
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

  it("shows the rules in effect against the fixed rule in counts, not certain yet while the range includes zero", async () => {
    installFetch(overview([learned()], rules()));
    renderView();
    const measure = await screen.findByTestId("si-folio-measure");
    expect(within(measure).getByTestId("si-folio-counts").textContent).toBe(
      "merged as built in 7 of 30 decisions drawn by lot, the fixed rule in 6 of 30",
    );
    expect(within(measure).getByTestId("si-folio-certainty").textContent).toBe("not certain yet");
    expect(measure.dataset.certainty).toBe("unclear");
    expect(measure.textContent).not.toMatch(/points|%/);
    expect(within(measure).queryByTestId("si-folio-guard")).toBeNull();

    const section = screen.getByTestId("shelf-si-folio");
    const rows = within(section).getAllByTestId("si-folio-learned");
    expect(rows).toHaveLength(1);
    expect(rows[0].textContent).toContain("Last runs a kind of work is judged mastered over");
    expect(within(rows[0]).getByTestId("si-folio-values").textContent).toBe("5 → 6");
    expect(rows[0].textContent).toContain("On trial");
    expect(within(section).getByTestId("si-folio-calibration-counts").textContent).toBe(
      "within 1 of the result in 3 of 5 goals before anything was learned · 2 of 2 since",
    );
    expect(within(section).getByTestId("si-folio-calibration").textContent).toContain("it decides nothing");
    expect(within(section).getByTestId("si-folio-log").textContent).toContain("61 decisions, 33 of them drawn by lot");
  });

  it("lists a learned value with its counts, and takes it back and locks it from its case file", async () => {
    const calls = installFetch(overview([learned()], rules()));
    renderView();
    const [row] = await screen.findAllByTestId("si-change-row");
    expect(row.dataset.surface).toBe("folio_policy");
    expect(row.textContent).toContain("Last runs a kind of work is judged mastered over");
    expect(within(row).getByTestId("si-change-proof").textContent).toBe(
      "merged as built in 9 of 24 decisions drawn by lot, the fixed rule in 6 of 24, better than the fixed rule",
    );

    fireEvent.click(within(screen.getByTestId("shelf-si-folio")).getByTestId("si-folio-learned"));
    const detail = await screen.findByTestId("si-change-detail");
    expect(within(detail).getByTestId("si-detail-values").textContent).toBe("5 → 6");
    expect(detail.textContent).toContain("As shipped: 5");
    expect(within(detail).getByTestId("si-detail-folio-admitted").textContent).toBe(
      "merged as built in 9 of 24 decisions drawn by lot, the fixed rule in 6 of 24, better than the fixed rule",
    );
    expect(detail.textContent).toContain("Replayed on 24 decisions drawn by lot that the learner never saw");
    expect(detail.textContent).toContain("compared with the fixed rule on every new decision");
    expect(detail.textContent).toContain("Folio's rule learner");

    fireEvent.click(within(detail).getByTestId("si-detail-lock"));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/self-improvement/locks")).toBe(true));
    const lock = calls.find((c) => c.url === "/api/self-improvement/locks");
    expect(JSON.parse(lock?.body ?? "{}")).toEqual({ surface: "folio_policy", target: "cell.mastered_span" });

    fireEvent.click(within(await screen.findByTestId("si-change-detail")).getByTestId("si-detail-undo"));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/self-improvement/changes/f1/undo")).toBe(true));
    await waitFor(() => expect(screen.queryAllByTestId("si-change-row")).toHaveLength(0));
  });

  it("says when Folio runs on the fixed rule, and when too few decisions were drawn by lot to tell", async () => {
    installFetch(
      overview(
        [],
        rules(
          { settings: rules().settings.map((s) => ({ ...s, learned: false, value: s.default })), changes: [], calibration: { band: 1, before: { hit: 0, of: 0 }, after: null }, last_round_ms: 0 },
          { learned_differs: false },
        ),
        [learned({ id: "f2", state: "proposed", admitted: null, since_ms: NOW - DAY, lockable: true })],
      ),
    );
    renderView();
    const measure = await screen.findByTestId("si-folio-measure");
    expect(measure.textContent).toContain("Folio runs on the fixed rule: no learned value is in effect.");
    expect(screen.queryAllByTestId("si-folio-learned")).toHaveLength(0);
    expect(screen.getByTestId("si-folio-calibration-counts").textContent).toBe("No goal has a result yet");
    expect(screen.getByTestId("si-folio-log").textContent).toContain("the learner has not looked yet");

    // A candidate waits for decisions drawn by lot and is never applied: no Take back.
    const [row] = screen.getAllByTestId("si-change-row");
    expect(row.textContent).toContain("waits for decisions drawn by lot to tell; not applied until then");
    expect(within(row).getByTestId("si-change-proof").textContent).toBe(
      "let in only if it starts work that merges as built more often than the fixed rule",
    );
    expect(within(row).queryByTestId("si-undo")).toBeNull();
  });

  it("says too few, and names the guardrail when a rule would start more mastered work", async () => {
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
    expect(within(measure).getByTestId("si-folio-counts").textContent).toBe("too few decisions drawn by lot to tell: 8 of 20");
    expect(within(measure).queryByTestId("si-folio-certainty")).toBeNull();

    fireEvent.click((await screen.findAllByTestId("si-change-row"))[0]);
    const detail = await screen.findByTestId("si-change-detail");
    expect(detail.textContent).toContain(
      "Would have started mastered work 40 times in 40 decisions, the fixed rule 0 times: turned down whatever it scores.",
    );
  });

  it("words an order by its names, first one first, and leaves the section out without Folio", async () => {
    const t = (key: string) =>
      ({
        "self_improvement.folio.then": ", then ",
        "self_improvement.folio.item.uncertain": "least certain",
        "self_improvement.folio.item.fewest": "fewest settled runs",
      })[key] ?? key;
    expect(folioValue(t, ["uncertain", "fewest"], "en")).toBe("least certain, then fewest settled runs");
    expect(folioValue(t, ["unknown"], "en")).toBe("unknown");
    expect(folioValue(t, 4, "en")).toBe("4");

    installFetch(overview([learned()], null));
    renderView();
    await screen.findAllByTestId("si-change-row");
    expect(screen.queryByTestId("shelf-si-folio")).toBeNull();
  });
});
