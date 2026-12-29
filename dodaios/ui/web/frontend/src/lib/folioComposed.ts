/**
 * Goals Folio composes from its goal grammar, as `/api/folio` sends them: a
 * sentence `<subject, metric, direction, target, window, guardrails>` over the
 * metrics of the kernel's registry (dodaios/folio/metrics.py). An open or ended
 * composed goal is a `FolioGoal` of the kind `composed`; one that waits for the
 * person (mode 1) is a `FolioWaitingGoal`.
 */
import type { FolioGoal } from "./folioApi";

/** A goal sentence of the grammar. */
export interface FolioSentence {
  /** `project`, `cell`, `source` or `folder`. */
  subject: string;
  /** Which one: "" or a level for the project, `source/kind/level` for a cell, a source, a folder ending in /. */
  of: string;
  metric: string;
  direction: "at_least" | "at_most";
  target: number;
  /** How many runs or proposals it counts. */
  span: number;
  /** Every metric that must not get worse while it counts: the ones its metric implies, then any it names. */
  guardrails: string[];
}

/** A goal a model composed that waits for the person to set it (mode 1). */
export interface FolioWaitingGoal {
  id: string;
  project: string;
  sentence: FolioSentence;
  at_ms: number;
}

const text = (value: unknown): string => (typeof value === "string" ? value : "");
const count = (value: unknown): number => (typeof value === "number" && Number.isFinite(value) ? value : 0);
const fields = (value: unknown): Record<string, unknown> =>
  value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};

function normalizeSentence(raw: unknown): FolioSentence {
  const said = fields(raw);
  return {
    subject: text(said.subject),
    of: text(said.of),
    metric: text(said.metric),
    direction: said.direction === "at_most" ? "at_most" : "at_least",
    target: count(said.target),
    span: count(said.span),
    guardrails: (Array.isArray(said.guardrails) ? said.guardrails : []).map(text).filter(Boolean),
  };
}

/** The goals that wait for the person; one without an id or a metric is no goal to set. */
export function normalizeWaitingGoals(raw: unknown): FolioWaitingGoal[] {
  return (Array.isArray(raw) ? raw : [])
    .map((item) => {
      const found = fields(item);
      return { id: text(found.id), project: text(found.project), sentence: normalizeSentence(found.sentence), at_ms: count(found.at_ms) };
    })
    .filter((item) => item.id && item.sentence.metric);
}

/** A composed goal's sentence, read back from the goal: its subject is `<subject>:<which one>`. */
export function composedSentence(goal: FolioGoal): FolioSentence {
  const at = goal.subject.indexOf(":");
  return {
    subject: at < 0 ? goal.subject : goal.subject.slice(0, at),
    of: at < 0 ? "" : goal.subject.slice(at + 1),
    metric: goal.metric,
    direction: goal.direction,
    target: goal.target,
    span: goal.span,
    guardrails: goal.guardrails.map((rail) => rail.metric),
  };
}
