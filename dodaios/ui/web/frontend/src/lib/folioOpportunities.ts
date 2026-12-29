/**
 * The newest opportunity round of a project, as `GET /api/folio` carries it in
 * `opportunities` (dodaios/folio/opportunities.py, docs/folio.md "Opportunities").
 *
 * A round writes candidate capabilities the project does not have yet, each
 * from one source and by one move, and keeps every candidate with how it
 * ended: refused (by a hard limit of the charter, the limit named, or by the
 * evidence rule of its source or move), a duplicate of what the map or an
 * earlier candidate holds, passed, or chosen for a bet. A backend without
 * rounds sends nothing, and the page shows nothing of them. One candidate of
 * any round is read by its id (`folioBetsApi.candidate`).
 *
 * Pure: no request is made here, so `folioApi.ts` can read it without a cycle.
 */

export type OpportunityState = "refused" | "duplicate" | "passed" | "chosen";

/**
 * The refusals a hard limit of the charter made: `limit`, a candidate the judgement
 * found crossing one; `invert_limit`, one whose move turns a hard limit around. A
 * round refuses for other reasons too (a source's evidence rule, a limit left
 * unjudged); those are not the charter's, and the page does not list them as such.
 */
export const CHARTER_REFUSALS: readonly string[] = ["limit", "invert_limit"];

/** Why a candidate was not passed on; `code` "" while it passes. */
export interface FolioOpportunityReason {
  /** `limit` (a hard limit of the charter), `duplicate`, or a rule of its source or move. */
  code: string;
  /** The first hard limit it crossed, word for word as the charter holds it. */
  limit: string;
  /** Every hard limit it crossed. */
  limits: string[];
  /** The one sentence the judgement gave, "" when none. */
  why: string;
  /** The refusal stands: a reshaped candidate crossed a limit again, or no reshaping came back. */
  final: boolean;
  /** The candidate this refused one was reshaped into, judged on its own; "" when none. */
  reshaped_into: string;
}

export interface FolioOpportunity {
  id: string;
  project: string;
  /** `need`, `adjacent`, `outside` or `transfer`. */
  source: string;
  /** `combine`, `transfer`, `invert`, `remove`, `automate` or `serve`. */
  move: string;
  /** The capability in a few words. */
  title: string;
  /** One or two sentences. */
  text: string;
  state: OpportunityState | string;
  reason: FolioOpportunityReason;
  /** The refused candidate this one reshapes; "" for one written in the round. */
  reshaped_from: string;
  at_ms: number;
}

export interface FolioOpportunityRound {
  project: string;
  /** When the newest round ran; 0 before the first. */
  at_ms: number;
  /** The newest round's candidates, the chosen first. */
  candidates: FolioOpportunity[];
}

const text = (value: unknown): string => (typeof value === "string" ? value : "");
const count = (value: unknown): number => (typeof value === "number" && Number.isFinite(value) ? value : 0);
const record = (value: unknown): Record<string, unknown> => (value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {});
const rows = (value: unknown): Record<string, unknown>[] => (Array.isArray(value) ? value.map(record) : []);

export function normalizeCandidate(raw: Record<string, unknown>): FolioOpportunity {
  const reason = record(raw.reason);
  return {
    id: text(raw.id),
    project: text(raw.project),
    source: text(raw.source),
    move: text(raw.move),
    title: text(raw.title) || text(raw.job),
    text: text(raw.text),
    state: text(raw.state),
    reason: {
      code: text(reason.code),
      limit: text(reason.limit),
      limits: Array.isArray(reason.limits) ? reason.limits.map(text).filter(Boolean) : [],
      why: text(reason.why),
      final: Boolean(reason.final),
      reshaped_into: text(reason.reshaped_into),
    },
    reshaped_from: text(raw.reshaped_from),
    at_ms: count(raw.at_ms),
  };
}

/** A candidate a hard limit of the charter refused, and no other refusal. */
export function refusedByCharter(candidate: FolioOpportunity): boolean {
  return candidate.state === "refused" && CHARTER_REFUSALS.includes(candidate.reason.code);
}

/** Every project's newest round; an answer without rounds gives none. */
export function normalizeOpportunityRounds(raw: unknown): FolioOpportunityRound[] {
  return rows(raw).map((round) => ({
    project: text(round.project),
    at_ms: count(record(round.round).at_ms),
    candidates: rows(round.candidates).map(normalizeCandidate),
  }));
}
