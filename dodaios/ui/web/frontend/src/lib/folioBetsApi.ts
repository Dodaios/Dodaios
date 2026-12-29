/**
 * A project's feature bets, as `/api/folio/projects/{key}/bets` answers them
 * (dodaios/folio/bets.py, docs/folio.md "Feature bets"), and the person's
 * decisions on them; with the capability map's routes the page needs beside
 * them: what the map holds nearest to a bet, and the person's words for an entry.
 *
 * A bet is a one-page case, then a prototype on a branch of its own, then a
 * trial behind a switch, then kept or removed by measured use. Nothing starts
 * by itself: the person decides at the case and again before the trial.
 *
 * A backend without bets answers the read with 404: `read` gives `null` then,
 * and the page shows nothing of bets. Every refusal comes back as a code
 * (`bet_one_at_a_time`, ...) that the page has words for.
 *
 * A bet names only the candidate it was drafted from (`opportunity`); the page
 * reads that candidate by its id (`candidate`), since its round is soon not the
 * newest one `GET /api/folio` carries.
 */
import { FolioApiError, normalizeCapability, type FolioCapability } from "@/lib/folioApi";
import { normalizeCandidate, type FolioOpportunity } from "@/lib/folioOpportunities";

export const BET_STAGES = ["case", "prototype", "trial", "removing", "restoring", "kept", "removed", "dropped", "shelved"] as const;
export type BetStage = (typeof BET_STAGES)[number];
/** The stages a bet has not ended in: the list's "Bets" section holds them. */
export const OPEN_STAGES: readonly BetStage[] = ["case", "prototype", "trial", "removing", "restoring"];

/** What a case says, each in a few sentences, in the order the page reads them. */
export const BET_CASE_FIELDS = ["problem", "audience", "why_now", "proof", "ends", "cost", "surface", "replaces"] as const;
export type BetCaseField = (typeof BET_CASE_FIELDS)[number];

export type FolioBetCase = Record<BetCaseField, string> & {
  /** Every service or server it needs to run; the charter decides whether it may. */
  services: string[];
  /** The switch its trial hides behind. */
  switch: string;
  /** It adds a new top-level place to the product. */
  new_place: boolean;
};

export interface FolioBetMeasure {
  /** `uses`: uses the person reports; `references`: lines naming `name` on the default branch. */
  kind: "uses" | "references" | "";
  at_least: number;
  days: number;
  name: string;
}

export interface FolioBetDecision {
  /** `prototype`, `trial`, `drop`, `shelve`, `end` or `restore`. */
  step: string;
  at_ms: number;
  /** The person's own words with a "not this", as they wrote them; "" for every other step. */
  reason: string;
}

export interface FolioBet {
  id: string;
  project: string;
  /** The opportunity it was drafted from; "" for a case written directly. */
  opportunity: string;
  title: string;
  case: FolioBetCase;
  measure: FolioBetMeasure;
  /** Its trial started: the measure can no longer change. */
  measure_fixed: boolean;
  new_place: boolean;
  stage: BetStage;
  removal: { tries: number; waits: string };
  prototype: {
    branch: string;
    /** The prototype's run, "" before it was built. */
    run: string;
    /** It can be looked at: its run waits for review or ended with a change. */
    ready: boolean;
    pr: { number: number; url: string } | null;
    /** What it established, from its run's summary. */
    established: string;
  };
  trial: { run: string; landed_ms: number; deadline_ms: number };
  /** "x of n": the use counted so far, of the use that keeps it. */
  reading: { count: number; of: number; at_ms: number; unreadable: boolean };
  /** How it ended: `code` and, where a trial was measured, its counts; empty while open. */
  result: {
    code: string;
    count: number;
    at_least: number;
    days: number;
    branch: string;
    established: string;
    reason: string;
  };
  decisions: FolioBetDecision[];
  created_ms: number;
  updated_ms: number;
  trial_ms: number;
  ended_ms: number;
}

export const SHARE_KINDS = ["upkeep", "improvement", "bets"] as const;
export type ShareKind = (typeof SHARE_KINDS)[number];

export interface FolioShares {
  /** The person's split of self-started work: whole numbers that make 100. */
  shares: Record<ShareKind, number>;
  /** Self-started work in the window, per share. */
  starts: Record<ShareKind, number>;
  total: number;
  days: number;
  /** Fewer starts than `needed` in the window: the split cannot be judged yet. */
  too_few: boolean;
  needed: number;
}

export interface FolioBetsPage {
  project: string;
  /** The newest first. */
  bets: FolioBet[];
  /** Cases waiting for the person, "x of n". */
  cases: { waiting: number; of: number };
  /** Bets past their case, "x of n". */
  past_case: { open: number; of: number };
  shares: FolioShares;
}

/** `end`: the person ends a trial; one that landed has its prepared removal queued (bets.end_trial). */
export type BetStep = "prototype" | "trial" | "drop" | "shelve" | "end" | "restore";

const text = (value: unknown): string => (typeof value === "string" ? value : "");
const count = (value: unknown): number => (typeof value === "number" && Number.isFinite(value) ? value : 0);
const record = (value: unknown): Record<string, unknown> => (value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {});
const rows = (value: unknown): Record<string, unknown>[] => (Array.isArray(value) ? value.map(record) : []);
const stage = (value: unknown): BetStage => ((BET_STAGES as readonly string[]).includes(text(value)) ? (text(value) as BetStage) : "case");

function normalizeBet(raw: Record<string, unknown>): FolioBet {
  const written = record(raw.case);
  const measure = record(raw.measure);
  const proto = record(raw.prototype);
  const pr = record(proto.pr);
  const trial = record(raw.trial);
  const reading = record(raw.reading);
  const result = record(raw.result);
  const removal = record(raw.removal);
  const kind = text(measure.kind);
  return {
    id: text(raw.id),
    project: text(raw.project),
    opportunity: text(raw.opportunity),
    title: text(raw.title),
    case: {
      ...(Object.fromEntries(BET_CASE_FIELDS.map((field) => [field, text(written[field])])) as Record<BetCaseField, string>),
      services: Array.isArray(written.services) ? written.services.map(text).filter(Boolean) : [],
      switch: text(written.switch),
      new_place: Boolean(written.new_place),
    },
    measure: { kind: kind === "uses" || kind === "references" ? kind : "", at_least: count(measure.at_least), days: count(measure.days), name: text(measure.name) },
    measure_fixed: Boolean(raw.measure_fixed),
    new_place: Boolean(raw.new_place),
    stage: stage(raw.stage),
    removal: { tries: count(removal.tries), waits: text(removal.waits) },
    prototype: {
      branch: text(proto.branch),
      run: text(proto.run),
      ready: Boolean(proto.ready),
      pr: count(pr.number) > 0 ? { number: count(pr.number), url: text(pr.url) } : null,
      established: text(proto.established),
    },
    trial: { run: text(trial.run), landed_ms: count(trial.landed_ms), deadline_ms: count(trial.deadline_ms) },
    reading: { count: count(reading.count), of: count(reading.of), at_ms: count(reading.at_ms), unreadable: Boolean(reading.unreadable) },
    result: {
      code: text(result.code),
      count: count(result.count),
      at_least: count(result.at_least),
      days: count(result.days),
      branch: text(result.branch),
      established: text(result.established),
      reason: text(result.reason),
    },
    decisions: rows(raw.decisions).map((decision) => ({ step: text(decision.step), at_ms: count(decision.at_ms), reason: text(decision.reason) })),
    created_ms: count(raw.created_ms),
    updated_ms: count(raw.updated_ms),
    trial_ms: count(raw.trial_ms),
    ended_ms: count(raw.ended_ms),
  };
}

const perShare = (raw: unknown): Record<ShareKind, number> => {
  const data = record(raw);
  return Object.fromEntries(SHARE_KINDS.map((kind) => [kind, count(data[kind])])) as Record<ShareKind, number>;
};

export function normalizeShares(raw: unknown): FolioShares {
  const data = record(raw);
  return {
    shares: perShare(data.shares),
    starts: perShare(data.starts),
    total: count(data.total),
    days: count(data.days),
    too_few: Boolean(data.too_few),
    needed: count(data.needed),
  };
}

export function normalizeBetsPage(raw: unknown): FolioBetsPage {
  const data = record(raw);
  const cases = record(data.cases);
  const past = record(data.past_case);
  return {
    project: text(data.project),
    bets: rows(data.bets).map(normalizeBet),
    cases: { waiting: count(cases.waiting), of: count(cases.of) },
    past_case: { open: count(past.open), of: count(past.of) },
    shares: normalizeShares(data.shares),
  };
}

async function call(path: string, method: "GET" | "POST" | "PUT" | "DELETE", body?: unknown, signal?: AbortSignal): Promise<unknown> {
  const res = await fetch(`/api/folio${path}`, {
    method,
    signal,
    ...(body === undefined ? {} : { body: JSON.stringify(body), headers: { "Content-Type": "application/json" } }),
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const answer = (await res.json()) as { detail?: unknown };
      if (typeof answer.detail === "string" && answer.detail.trim()) detail = answer.detail;
    } catch {
      /* not JSON: the status line is all there is to say */
    }
    throw new FolioApiError(detail, res.status);
  }
  const answer = await res.text();
  return answer ? (JSON.parse(answer) as unknown) : null;
}

const project = (key: string) => `/projects/${encodeURIComponent(key)}`;
const bet = (id: string) => `/bets/${encodeURIComponent(id)}`;

export const folioBetsApi = {
  /** The project's bets, its guards and shares; `null` when this backend has no bets. */
  async read(key: string, signal?: AbortSignal): Promise<FolioBetsPage | null> {
    try {
      return normalizeBetsPage(await call(`${project(key)}/bets`, "GET", undefined, signal));
    } catch (error) {
      if (error instanceof FolioApiError && (error.status === 404 || error.status === 405)) return null;
      throw error;
    }
  },
  /**
   * The person's decision on a bet. A "not this" carries their reason exactly as they
   * wrote it: nothing is trimmed or reworded on the way.
   */
  decide: (id: string, step: BetStep, reason?: string) =>
    call(`${bet(id)}/${step}`, "POST", step === "drop" ? { reason: reason ?? "" } : {}),
  /** One use of a running trial, as the person reports it. */
  use: (id: string) => call(`${bet(id)}/uses`, "POST", {}),
  /** The person's split of self-started work. */
  setShares: async (key: string, shares: Record<ShareKind, number>) => normalizeShares(await call(`${project(key)}/shares`, "PUT", shares)),
  /** The entries of the capability map nearest to a text, the closest first; a stale one among them. */
  async nearest(key: string, words: string, signal?: AbortSignal): Promise<FolioCapability[]> {
    const answer = record(await call(`${project(key)}/capabilities/nearest?text=${encodeURIComponent(words)}`, "GET", undefined, signal));
    return rows(answer.entries).map((entry) => normalizeCapability(entry as Partial<FolioCapability>));
  },
  /** One candidate of the project's opportunity rounds by its id, from whichever round; `null` once none has it. */
  async candidate(key: string, id: string, signal?: AbortSignal): Promise<FolioOpportunity | null> {
    try {
      return normalizeCandidate(record(await call(`${project(key)}/opportunities/${encodeURIComponent(id)}`, "GET", undefined, signal)));
    } catch (error) {
      if (error instanceof FolioApiError && error.status === 404) return null;
      throw error;
    }
  },
  /** The person's words for an entry of the capability map. */
  editCapability: (id: string, change: { job?: string; area?: string }) => call(`/capabilities/${encodeURIComponent(id)}`, "PUT", change),
  /** Take an entry off the capability map. */
  removeCapability: (id: string) => call(`/capabilities/${encodeURIComponent(id)}`, "DELETE"),
};
