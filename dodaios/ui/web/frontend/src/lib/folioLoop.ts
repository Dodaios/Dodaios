/**
 * The five steps of one experiment and where a run's stage stands among them, as the
 * Folio page draws a run (`views/folio/Runs.tsx`).
 */

import type { RunStage } from "./folioApi";

/** The five steps of one experiment, as the page draws them. */
export const LOOP_STEPS = ["observe", "hypothesize", "experiment", "verify", "learn"] as const;
export type LoopStep = (typeof LOOP_STEPS)[number];

const STEP_OF_STAGE: Record<RunStage, LoopStep> = {
  worktree: "experiment",
  coding: "experiment",
  judging: "verify",
  critic: "verify",
  pushing: "verify",
  review: "verify",
  landing: "learn",
  done: "learn",
};

/**
 * Where a run stands in the loop. Observing and stating the hypothesis happen
 * before a run exists, so a run is never earlier than the experiment; an
 * unknown stage reads as the experiment too.
 */
export function loopStep(stage: string): LoopStep {
  return STEP_OF_STAGE[stage as RunStage] ?? "experiment";
}

/** Whether every step of the loop is behind this run. */
export function loopDone(stage: string): boolean {
  return stage === "done";
}
