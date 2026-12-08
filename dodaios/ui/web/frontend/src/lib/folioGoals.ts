/**
 * Types and normalizer for a Folio goal, held as a bet: what led to it, what it
 * predicted, what it counted, the guardrails it kept and how it ended. `folioApi`
 * re-exports the types, so a view imports them from there.
 */

import { count, fields, list, text, texts } from "./folioRead";

/** `level`: reach the next level. `source`: propose better work. `nudges`: need fewer follow-up orders. */
export type GoalKind = "level" | "source" | "nudges";
/**
 * `open`, then one end: `met`, `met_at_a_cost` (the target was reached while a guardrail fell),
 * `missed`, `given_up` (its window can no longer be filled) or `superseded` (another goal
 * replaced it).
 */
export type GoalState = "open" | "met" | "met_at_a_cost" | "missed" | "given_up" | "superseded";

/** How much of a goal's window is in (`counted`) and what its metric stands at (`value`). */
export interface FolioGoalNumbers {
  counted: number;
  value: number;
}

/** Why a goal was opened: the kind of observation and the runs or proposals behind it. */
export interface FolioGoalTrigger {
  /** `below_top_level`, `unwanted_proposals`, `many_follow_ups`; "" for a goal from before. */
  kind: string;
  runs: string[];
  proposals: string[];
}

/**
 * What the assistant expected when it opened the goal, from counts only: "expects `value` of
 * `span`; so far here `so_far.value` of `so_far.counted`". Written once, never changed.
 */
export interface FolioGoalPrediction {
  /** The goal's metric expected over its window; null when `too_few`. */
  value: number | null;
  span: number;
  /** The record it was counted from. */
  so_far: FolioGoalNumbers;
  /** The record held fewer than `needed`: too few to say. */
  too_few: boolean;
  needed: number;
}

/** A metric that must not get worse while the goal is open. */
export interface FolioGoalGuardrail {
  /** `clean_runs`, `started_proposals` (must not fall) or `median_nudges` (must not rise). */
  metric: string;
  /** What it stood at over the last `span` before the goal. */
  baseline: FolioGoalNumbers;
  /** What it stands at over the goal's window; for a goal that ended, what it ended at. */
  reading: FolioGoalNumbers;
  /** The window is full and the metric is worse than its baseline. */
  fell: boolean;
  /** The baseline held fewer than the window, so the guardrail is not judged. */
  too_few: boolean;
}

/** A goal or a lesson a goal came from. */
export interface FolioGoalParent {
  kind: "goal" | "lesson";
  id: string;
}

/** Why a goal ended. `code` is "" while it is open and for a goal from before. */
export interface FolioGoalReason {
  /**
   * `target_met`, `target_missed`, `guardrail_fell`, `project_off`, `project_gone`,
   * `source_off`, `level_fell`, `not_this_one`.
   */
  code: string;
  /** With `guardrail_fell`: the metrics that fell. */
  guardrails: string[];
  /** With `level_fell`: the id of the goal that replaced this one. */
  by: string;
  /** With `not_this_one`: the person's reason. */
  text: string;
  /** With `not_this_one`: until when no goal of this kind and subject is opened; 0 without. */
  until_ms: number;
}

/** A run or a proposal a goal names: one it counted, or one behind its trigger. */
export interface FolioGoalItem {
  id: string;
  kind: "run" | "proposal";
  /** The title of its work; "" when the backend does not know it. */
  title: string;
  /** How a run ended (`clean`, `corrected`, `closed`, `failed`, `declined`) or a proposal's state. */
  outcome: string;
  /** The run to open; "" for a proposal that never became one. */
  run: string;
  at_ms: number;
}

/**
 * Why a missed goal was missed (#2348), when the backend examined it: `wrong_goal`,
 * `wrong_plan`, `execution`, `surroundings`, `chance` or `not_examined`.
 */
export interface FolioGoalCause {
  code: string;
  /** The runs the cause rests on, with the passage quoted from each, when the backend names them. */
  evidence: { run: string; quote: string }[];
  /** Until when this kind of goal rests, when the backend says; 0 without. */
  until_ms: number;
}

/**
 * A measurable goal the assistant set itself, held as a bet. Its target, prediction and
 * guardrails never change after it was opened.
 */
export interface FolioGoal {
  id: string;
  project: string;
  kind: GoalKind;
  /** The level whose runs count, or the source of the proposals; "" for `nudges`. */
  subject: string;
  target: number;
  /** How many runs or proposals after the goal was opened are counted. */
  span: number;
  unit: "runs" | "proposals";
  /** The numbers it started from. */
  baseline: FolioGoalNumbers;
  state: GoalState;
  /** The numbers so far; for a settled goal, the numbers it was settled with. */
  progress: FolioGoalNumbers;
  opened_ms: number;
  settled_ms: number;
  trigger: FolioGoalTrigger;
  /** Null for a goal from before goals held a prediction. */
  prediction: FolioGoalPrediction | null;
  guardrails: FolioGoalGuardrail[];
  parents: FolioGoalParent[];
  reason: FolioGoalReason;
  /** Who set it: the assistant, or the person. Every goal so far is the assistant's. */
  origin: "assistant" | "person";
  /** The person pinned it: it stands first. */
  pinned: boolean;
  /** The person locked it: the assistant does not replace it. */
  locked: boolean;
  /** What it counted, the oldest first: one entry per filled place of its window. */
  window: FolioGoalItem[];
  /** The runs or proposals its trigger names, the newest first. */
  behind: FolioGoalItem[];
  /** The lesson it left, if any. */
  lesson: { id: string; text: string; ts_ms: number } | null;
  /** The cause of a miss, when the backend has one; null when it has none. */
  cause: FolioGoalCause | null;
}

function normalizeNumbers(raw: unknown): FolioGoalNumbers {
  const numbers = (raw && typeof raw === "object" ? raw : {}) as Partial<FolioGoalNumbers>;
  return { counted: count(numbers.counted), value: count(numbers.value) };
}

export const GOAL_KINDS: readonly string[] = ["level", "source", "nudges"];
const GOAL_STATES: readonly string[] = ["open", "met", "met_at_a_cost", "missed", "given_up", "superseded"];

function normalizePrediction(raw: unknown): FolioGoalPrediction | null {
  const said = fields(raw);
  if (!("so_far" in said)) return null;
  const value = typeof said.value === "number" && Number.isFinite(said.value) ? said.value : null;
  return {
    value,
    span: count(said.span),
    so_far: normalizeNumbers(said.so_far),
    // A prediction without a value is never shown as an expected 0.
    too_few: said.too_few === true || value === null,
    needed: count(said.needed),
  };
}

function normalizeGuardrail(raw: unknown): FolioGoalGuardrail {
  const rail = fields(raw);
  return {
    metric: text(rail.metric),
    baseline: normalizeNumbers(rail.baseline),
    reading: normalizeNumbers(rail.reading),
    fell: rail.fell === true,
    too_few: rail.too_few === true,
  };
}

function normalizeParent(raw: unknown): FolioGoalParent {
  const parent = fields(raw);
  return { kind: parent.kind === "lesson" ? "lesson" : "goal", id: text(parent.id) };
}

function normalizeItem(raw: unknown): FolioGoalItem {
  const item = fields(raw);
  return {
    id: text(item.id),
    kind: item.kind === "proposal" ? "proposal" : "run",
    title: text(item.title),
    outcome: text(item.outcome),
    run: text(item.run),
    at_ms: count(item.at_ms),
  };
}

/**
 * The cause of a miss, read wherever the backend puts it: `cause` on the goal or in its
 * `reason`, as a word or as `{code, evidence, until_ms}`. Null when there is none.
 */
function normalizeCause(raw: Record<string, unknown>): FolioGoalCause | null {
  const reason = fields(raw.reason);
  const said = raw.cause ?? reason.cause;
  const shape = fields(said);
  const code = typeof said === "string" ? said : text(shape.code) || text(shape.cause) || text(shape.kind);
  if (!code) return null;
  const evidence = list<unknown>(shape.evidence ?? reason.evidence ?? shape.quotes ?? reason.quotes)
    .map((entry) => fields(entry))
    .map((entry) => ({ run: text(entry.run) || text(entry.id), quote: text(entry.quote) || text(entry.passage) || text(entry.text) }))
    .filter((entry) => entry.run || entry.quote);
  return { code, evidence, until_ms: count(shape.until_ms) || count(reason.rests_until_ms) };
}

export function normalizeGoal(raw: Partial<FolioGoal>): FolioGoal {
  const loose = raw as Record<string, unknown>;
  const lesson = fields(fields(loose.followed).lesson);
  return {
    id: text(raw.id),
    project: text(raw.project),
    kind: text(raw.kind) as GoalKind,
    subject: text(raw.subject),
    target: count(raw.target),
    span: count(raw.span),
    unit: raw.unit === "proposals" ? "proposals" : "runs",
    baseline: normalizeNumbers(raw.baseline),
    state: GOAL_STATES.includes(text(raw.state)) ? (raw.state as GoalState) : "open",
    progress: normalizeNumbers(raw.progress),
    opened_ms: count(raw.opened_ms),
    settled_ms: count(raw.settled_ms),
    trigger: {
      kind: text(fields(raw.trigger).kind),
      runs: texts(fields(raw.trigger).runs),
      proposals: texts(fields(raw.trigger).proposals),
    },
    prediction: normalizePrediction(raw.prediction),
    guardrails: list<unknown>(raw.guardrails)
      .map(normalizeGuardrail)
      .filter((rail) => rail.metric),
    parents: list<unknown>(raw.parents)
      .map(normalizeParent)
      .filter((parent) => parent.id),
    reason: {
      code: text(fields(raw.reason).code),
      guardrails: texts(fields(raw.reason).guardrails),
      by: text(fields(raw.reason).by),
      text: text(fields(raw.reason).text),
      until_ms: count(fields(raw.reason).until_ms),
    },
    origin: loose.origin === "person" ? "person" : "assistant",
    pinned: raw.pinned === true,
    locked: raw.locked === true,
    window: list<unknown>(raw.window)
      .map(normalizeItem)
      .filter((item) => item.id),
    behind: list<unknown>(raw.behind)
      .map(normalizeItem)
      .filter((item) => item.id),
    lesson: text(lesson.id) ? { id: text(lesson.id), text: text(lesson.text), ts_ms: count(lesson.ts_ms) } : null,
    cause: normalizeCause(loose),
  };
}
