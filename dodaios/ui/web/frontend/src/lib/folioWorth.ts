/**
 * Types and normalizers for the weekly question "was it worth it?" (dodaios/folio/worth.py,
 * docs/folio.md "Was it worth it?"): the question `GET /api/folio` carries under `worth`,
 * what `POST /api/folio/worth` answers, and the counts per project under `record[].worth`.
 */

function fields(raw: unknown): Record<string, unknown> {
  return raw && typeof raw === "object" && !Array.isArray(raw) ? (raw as Record<string, unknown>) : {};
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

/** The answers to "was it worth it?" on one kind of goal or kind of work: counts only. */
export interface FolioWorthCount {
  worth: number;
  not_worth: number;
  /** Every answer: a question left unanswered is not one. */
  answered: number;
  /** Fewer answers than `needed`: too few to say anything yet. */
  too_few: boolean;
  needed: number;
}

export interface FolioWorthGoal extends FolioWorthCount {
  kind: string;
  /** The kind rests until then (two "not worth it" in a row); 0 when it does not. */
  rest_until_ms: number;
}

export interface FolioWorthCell extends FolioWorthCount {
  source: string;
  kind: string;
  level: number;
}

export interface FolioWorthRecord {
  goals: FolioWorthGoal[];
  cells: FolioWorthCell[];
}

/**
 * The weekly question: was one finished piece of work worth it? `facts` name it:
 * a goal's kind, subject, numbers and end, or a merged run's title and kind of work.
 */
export interface FolioWorthQuestion {
  id: string;
  project: string;
  about: "goal" | "run";
  ref: string;
  topic: string;
  facts: {
    kind: string;
    subject: string;
    target: number;
    span: number;
    unit: string;
    state: string;
    title: string;
    source: string;
    level: number;
  };
  finished_ms: number;
  asked_ms: number;
  /** It disappears unanswered then. */
  until_ms: number;
  /** The longest sentence the backend keeps with the answer (it refuses a longer one); 0 when it did not say. */
  note_chars: number;
}

/** Whether the question is on, and the one the page shows (at most one). */
export interface FolioWorth {
  asking: boolean;
  question: FolioWorthQuestion | null;
}

function normalizeWorthCount(raw: Record<string, unknown>): FolioWorthCount {
  return {
    worth: count(raw.worth),
    not_worth: count(raw.not_worth),
    answered: count(raw.answered),
    too_few: raw.too_few !== false,
    needed: count(raw.needed),
  };
}

export function normalizeWorthRecord(raw: unknown): FolioWorthRecord {
  const data = fields(raw);
  return {
    goals: list<unknown>(data.goals).map((row) => {
      const known = fields(row);
      return { kind: text(known.kind), ...normalizeWorthCount(known), rest_until_ms: count(known.rest_until_ms) };
    }),
    cells: list<unknown>(data.cells).map((row) => {
      const known = fields(row);
      return { source: text(known.source), kind: text(known.kind), level: count(known.level), ...normalizeWorthCount(known) };
    }),
  };
}

function normalizeWorthQuestion(raw: unknown): FolioWorthQuestion | null {
  const data = fields(raw);
  if (!text(data.id)) return null;
  const facts = fields(data.facts);
  return {
    id: text(data.id),
    project: text(data.project),
    about: data.about === "goal" ? "goal" : "run",
    ref: text(data.ref),
    topic: text(data.topic),
    facts: {
      kind: text(facts.kind),
      subject: text(facts.subject),
      target: count(facts.target),
      span: count(facts.span),
      unit: text(facts.unit),
      state: text(facts.state),
      title: text(facts.title),
      source: text(facts.source),
      level: count(facts.level),
    },
    finished_ms: count(data.finished_ms),
    asked_ms: count(data.asked_ms),
    until_ms: count(data.until_ms),
    note_chars: count(data.note_chars),
  };
}

/** The weekly question as the page reads it: on unless the person switched it off. */
export function normalizeWorth(raw: unknown): FolioWorth {
  const data = fields(raw);
  return { asking: data.asking !== false, question: normalizeWorthQuestion(data.question) };
}
