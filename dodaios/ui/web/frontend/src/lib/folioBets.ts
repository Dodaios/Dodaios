/**
 * What the person's decisions on feature bets teach, as `GET /api/folio` sends it in
 * `record[].bets` (dodaios/folio/record.py, docs/folio.md "What the person's decisions
 * teach"): per cell of bets (one source of opportunities with one move) its counts,
 * whether they are too few to say, and its rest with since when, until when and why.
 * Every number is a count.
 */

/** One case the person turned down, among those that rest a cell of bets: their words as typed. */
export interface FolioBetRestCase {
  id: string;
  title: string;
  reason: string;
}

/** Why and how long a cell of bets rests: its last cases were turned down. */
export interface FolioBetRest {
  since_ms: number;
  until_ms: number;
  cases: FolioBetRestCase[];
}

/** What the person made of the cases one source and move of opportunities brought, in counts. */
export interface FolioBetCell {
  source: string;
  move: string;
  shown: number;
  taken: number;
  turned_down: number;
  further: number;
  kept: number;
  removed: number;
  fruitful: number;
  decided: number;
  /** Fewer decided cases than `needed`: the record has too few to say. */
  too_few: boolean;
  needed: number;
  /** When the person last decided one of its cases or kept one of its bets. */
  at_ms: number;
  rest: FolioBetRest | null;
}

/** The record of feature bets of one project (#2361). */
export interface FolioBetRecord {
  cells: FolioBetCell[];
}

function list<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : [];
}
function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}
function count(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

function normalizeBetCell(raw: Partial<FolioBetCell>): FolioBetCell {
  const rest = raw.rest && typeof raw.rest === "object" ? (raw.rest as Partial<FolioBetRest>) : null;
  return {
    source: text(raw.source),
    move: text(raw.move),
    shown: count(raw.shown),
    taken: count(raw.taken),
    turned_down: count(raw.turned_down),
    further: count(raw.further),
    kept: count(raw.kept),
    removed: count(raw.removed),
    fruitful: count(raw.fruitful),
    decided: count(raw.decided),
    too_few: Boolean(raw.too_few),
    needed: count(raw.needed),
    at_ms: count(raw.at_ms),
    rest: rest
      ? {
          since_ms: count(rest.since_ms),
          until_ms: count(rest.until_ms),
          cases: list<Partial<FolioBetRestCase>>(rest.cases).map((one) => ({
            id: text(one.id),
            title: text(one.title),
            reason: text(one.reason),
          })),
        }
      : null,
  };
}

/** A project's record of bets as the page reads it; a cell without a source or a move is left out. */
export function normalizeBetRecord(raw: unknown): FolioBetRecord {
  const found = raw && typeof raw === "object" && !Array.isArray(raw) ? (raw as { cells?: unknown }) : {};
  return {
    cells: list<Partial<FolioBetCell>>(found.cells)
      .map(normalizeBetCell)
      .filter((cell) => cell.source && cell.move),
  };
}
