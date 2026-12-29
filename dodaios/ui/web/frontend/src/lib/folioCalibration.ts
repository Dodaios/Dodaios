/**
 * The `calibration` part of `GET /api/folio` (`dodaios/folio/calibration.py`):
 * how close the assistant's predictions come to its results, per kind of goal
 * and over time, and the line of its goals.
 *
 * Every number is a count. `normalizeCalibration` fills what an answer leaves
 * out, so a backend that is older or younger than the page never takes it down.
 */

/** What the counts of one kind of goal say. */
export type CalibrationVerdict = "too_few" | "too_much" | "too_little" | "right";
/** Whether the latest predictions sit closer to their results than the first. */
export type CalibrationTrend = "too_few" | "closer" | "further" | "same";

/** Predicted against reached for one kind of goal, summed over its scored goals. */
export interface FolioCalibrationKind {
  kind: string;
  /** The metric the kind's goals are measured with; "" when they differ. */
  metric: string;
  unit: "runs" | "proposals" | "";
  /** Scored goals: measured to the end, with a prediction. */
  goals: number;
  predicted: number;
  reached: number;
  /** The windows of those goals, added up. */
  span: number;
  /** Predictions within rounding of their result. */
  right: number;
  too_few: boolean;
  verdict: CalibrationVerdict;
  /** When the newest of them was judged. */
  at_ms: number;
}

export interface FolioCalibrationHalf {
  goals: number;
  right: number;
}

/** The first scored goals against the latest, once there are enough for both. */
export interface FolioCalibrationOverTime {
  goals: number;
  needed: number;
  half: number;
  too_few: boolean;
  first: FolioCalibrationHalf | null;
  latest: FolioCalibrationHalf | null;
  verdict: CalibrationTrend;
  at_ms: number;
}

/** A run or a proposal a goal's window counted. */
export interface FolioLineItem {
  id: string;
  type: "run" | "proposal";
  title: string;
  /** How a run ended (clean, corrected, closed, failed, declined) or a proposal's state. */
  outcome: string;
  /** The run to open, "" for a proposal that never became one. */
  run: string;
  at_ms: number;
}

export interface FolioLineLesson {
  id: string;
  text: string;
  ts_ms: number;
}

/** One goal on the line. */
export interface FolioLineGoal {
  id: string;
  kind: string;
  subject: string;
  metric: string;
  target: number;
  span: number;
  unit: "runs" | "proposals";
  state: string;
  cause: string;
  opened_ms: number;
  settled_ms: number;
  /** The time its row shows and the line is ordered by: when it was judged, or opened while open. */
  at_ms: number;
  /** What it expected; null when it had too few to say. */
  predicted: number | null;
  /** How much of its window is in, and its metric over that. */
  counted: number;
  value: number;
  /** It counts for calibration. */
  scored: boolean;
  /** Its prediction was right; null when it does not count. */
  right: boolean | null;
  /** What its window counted, the oldest first. */
  window: FolioLineItem[];
  parents: { kind: "goal" | "lesson"; id: string }[];
  /** The goals that came from it, the oldest first. */
  children: string[];
  /** The lessons of its time, the newest first. */
  lessons: FolioLineLesson[];
}

export interface FolioCalibration {
  project: string;
  /** Scored goals a kind needs before its counts say anything. */
  needed: number;
  kinds: FolioCalibrationKind[];
  over_time: FolioCalibrationOverTime;
  /** The project's goals, the newest first by the time each row shows (`at_ms`). */
  line: FolioLineGoal[];
}

// ------------------------------------------------------------------ reading

function fields(raw: unknown): Record<string, unknown> {
  return raw && typeof raw === "object" && !Array.isArray(raw) ? (raw as Record<string, unknown>) : {};
}

function list(raw: unknown): unknown[] {
  return Array.isArray(raw) ? raw : [];
}

function text(raw: unknown): string {
  return typeof raw === "string" ? raw : raw == null ? "" : String(raw);
}

/** A count or a sum of counts (a half where a median is in it); never negative, never NaN. */
function amount(raw: unknown): number {
  const value = typeof raw === "number" ? raw : Number(raw);
  return Number.isFinite(value) && value > 0 ? value : 0;
}

const VERDICTS: readonly string[] = ["too_few", "too_much", "too_little", "right"];
const TRENDS: readonly string[] = ["too_few", "closer", "further", "same"];

function unitOf(raw: unknown): "runs" | "proposals" | "" {
  return raw === "runs" || raw === "proposals" ? raw : "";
}

function normalizeKind(raw: unknown): FolioCalibrationKind {
  const row = fields(raw);
  const goals = amount(row.goals);
  const verdict = text(row.verdict);
  return {
    kind: text(row.kind),
    metric: text(row.metric),
    unit: unitOf(row.unit),
    goals,
    predicted: amount(row.predicted),
    reached: amount(row.reached),
    span: amount(row.span),
    right: amount(row.right),
    too_few: row.too_few !== false,
    // A verdict this page has no words for reads as too few, never as a claim.
    verdict: (VERDICTS.includes(verdict) ? verdict : "too_few") as CalibrationVerdict,
    at_ms: amount(row.at_ms),
  };
}

function normalizeHalf(raw: unknown): FolioCalibrationHalf | null {
  const half = fields(raw);
  return "goals" in half ? { goals: amount(half.goals), right: amount(half.right) } : null;
}

function normalizeOverTime(raw: unknown): FolioCalibrationOverTime {
  const span = fields(raw);
  const first = normalizeHalf(span.first);
  const latest = normalizeHalf(span.latest);
  const verdict = text(span.verdict);
  const known = TRENDS.includes(verdict) && first && latest ? verdict : "too_few";
  return {
    goals: amount(span.goals),
    needed: amount(span.needed),
    half: amount(span.half),
    too_few: known === "too_few",
    first,
    latest,
    verdict: known as CalibrationTrend,
    at_ms: amount(span.at_ms),
  };
}

function normalizeItem(raw: unknown): FolioLineItem {
  const item = fields(raw);
  return {
    id: text(item.id),
    type: item.type === "proposal" ? "proposal" : "run",
    title: text(item.title),
    outcome: text(item.outcome),
    run: text(item.run),
    at_ms: amount(item.at_ms),
  };
}

function normalizeLesson(raw: unknown): FolioLineLesson {
  const lesson = fields(raw);
  return { id: text(lesson.id), text: text(lesson.text), ts_ms: amount(lesson.ts_ms) };
}

function normalizeLineGoal(raw: unknown): FolioLineGoal {
  const goal = fields(raw);
  const predicted = typeof goal.predicted === "number" && Number.isFinite(goal.predicted) ? goal.predicted : null;
  const state = text(goal.state) || "open";
  const opened = amount(goal.opened_ms);
  const settled = amount(goal.settled_ms);
  return {
    id: text(goal.id),
    kind: text(goal.kind),
    subject: text(goal.subject),
    metric: text(goal.metric),
    target: amount(goal.target),
    span: amount(goal.span),
    unit: goal.unit === "proposals" ? "proposals" : "runs",
    state,
    cause: text(goal.cause),
    opened_ms: opened,
    settled_ms: settled,
    // An answer without it: the same rule the backend orders the line by.
    at_ms: amount(goal.at_ms) || (state !== "open" && settled ? settled : opened),
    predicted,
    counted: amount(goal.counted),
    value: amount(goal.value),
    scored: goal.scored === true,
    right: goal.scored === true && typeof goal.right === "boolean" ? goal.right : null,
    window: list(goal.window).map(normalizeItem).filter((item) => item.id),
    parents: list(goal.parents)
      .map((parent) => fields(parent))
      .map((parent) => ({ kind: parent.kind === "lesson" ? ("lesson" as const) : ("goal" as const), id: text(parent.id) }))
      .filter((parent) => parent.id),
    children: list(goal.children).map(text).filter(Boolean),
    lessons: list(goal.lessons).map(normalizeLesson).filter((lesson) => lesson.id),
  };
}

/** One project's calibration with every list and every nested record present. */
export function normalizeCalibration(raw: unknown): FolioCalibration {
  const part = fields(raw);
  return {
    project: text(part.project),
    needed: amount(part.needed),
    kinds: list(part.kinds)
      .map(normalizeKind)
      .filter((row) => row.kind && row.goals > 0),
    over_time: normalizeOverTime(part.over_time),
    line: list(part.line)
      .map(normalizeLineGoal)
      .filter((goal) => goal.id),
  };
}
