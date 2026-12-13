import { useCallback, useEffect, useRef, useState } from "react";

import type { TimelineItem, ToolBlock, TurnBlock, TurnStatus } from "@/components/agentchat/reduce";
import { assistantNow } from "@/components/home/assistantNow";
import type { Pet } from "@/lib/petsApi";
import { ONE_SHOT_MS, type PetState } from "@/lib/petStates";
import { usePrefersReducedMotion } from "@/lib/windowActivity";

/** High-level working cue used to pick context-appropriate one-shot working acts. */
export type WorkActivityCue =
  | "coding"
  | "building"
  | "reading"
  | "searching"
  | "thinking"
  | "talking"
  | "error";

/** Delay between periodic one-shot working acts while Dodaios stays busy. */
export const WORK_ACT_INTERVAL_MS = 3800;

/** Ordered candidate working acts per cue, cycled smoothly during sustained work. */
const ACTS_BY_CUE: Readonly<Record<WorkActivityCue, readonly string[]>> = {
  coding: ["work_turbo", "work_build", "work_eureka", "work_sip"],
  building: ["work_build", "work_turbo", "work_eureka", "work_sip"],
  reading: ["work_read", "work_eureka", "work_sip"],
  searching: ["work_read", "work_eureka", "work_turbo"],
  thinking: ["work_eureka", "work_sip", "work_read"],
  talking: [],
  error: [],
};

/**
 * Pick the next available working act for `pet` matching `cue` at `cycleIndex`.
 * Returns `null` when the pet has no acts sheet, no matching act, or the cue
 * should keep its dedicated row uninterrupted (e.g. talking / error).
 */
export function pickWorkAct(
  pet: Pick<Pet, "acts" | "acts_sheet_url"> | null | undefined,
  cue: WorkActivityCue | null | undefined,
  cycleIndex: number,
): string | null {
  if (!pet?.acts || !pet.acts_sheet_url || !cue) return null;
  const candidates = ACTS_BY_CUE[cue];
  if (!candidates || candidates.length === 0) return null;
  const available = candidates.filter((name) => Boolean(pet.acts?.[name]));
  if (available.length === 0) return null;
  const idx = ((cycleIndex % available.length) + available.length) % available.length;
  return available[idx] ?? null;
}

/**
 * Periodically triggers one-shot working acts while `active` is true so long
 * working turns stay lively (turbo typing, wrench building, reading scroll,
 * lightbulb eureka, cozy coffee sip) instead of repeating one short loop.
 *
 * Respects `prefers-reduced-motion` and clears immediately when work stops or
 * switches to talking/error.
 */
export function useWorkingAct(
  pet: Pick<Pet, "acts" | "acts_sheet_url"> | null | undefined,
  active: boolean,
  cue: WorkActivityCue | null | undefined,
  intervalMs = WORK_ACT_INTERVAL_MS,
): { act: string | null; onActComplete: () => void } {
  const reduced = usePrefersReducedMotion();
  const [act, setAct] = useState<string | null>(null);
  const cycleRef = useRef(0);

  const canAct = Boolean(
    active &&
      !reduced &&
      pet?.acts_sheet_url &&
      pet?.acts &&
      cue &&
      ACTS_BY_CUE[cue].length > 0,
  );

  // Stop any in-flight working act right away when work ends or enters talking/error.
  useEffect(() => {
    if (!canAct) {
      setAct(null);
    }
  }, [canAct]);

  // Schedule the next flourish after the base loop has played for `intervalMs`.
  useEffect(() => {
    if (!canAct || act !== null) return;
    const timer = window.setTimeout(() => {
      const next = pickWorkAct(pet, cue, cycleRef.current);
      cycleRef.current += 1;
      if (next) setAct(next);
    }, intervalMs);
    return () => window.clearTimeout(timer);
  }, [canAct, act, pet, cue, intervalMs]);

  const onActComplete = useCallback(() => {
    setAct(null);
  }, []);

  return { act: canAct ? act : null, onActComplete };
}

function isRunningTool(tool: ToolBlock): boolean {
  return (
    tool.output === null &&
    !tool.isError &&
    (!tool.subagent || tool.subagent.status === "running")
  );
}

/** Classify a running tool name into a working cue for act choreography. */
export function workCueForToolName(rawName: string): WorkActivityCue {
  const shortName = rawName.split("__").pop() ?? rawName;
  const lower = shortName.toLowerCase();
  if (/search|grep|find|glob|web|lookup|list|ls|dir|tree|fetch|download|browse|navigate|url/.test(lower)) {
    return "searching";
  }
  if (/read|view|open|cat|get_file/.test(lower)) {
    return "reading";
  }
  if (/edit|patch|update_file|replace|write|create_file|save/.test(lower)) {
    return "building";
  }
  if (/memory|remember|recall|dodaios_doc|soul|note/.test(lower)) {
    return "thinking";
  }
  return "coding";
}

/** Derive both the pet row and the working-act cue from a running turn's blocks. */
export function petActivityForBlocks(
  blocks: readonly TurnBlock[] | undefined,
): { state: PetState; cue: WorkActivityCue } {
  if (!blocks || blocks.length === 0) {
    return { state: "thinking", cue: "thinking" };
  }
  for (let i = blocks.length - 1; i >= 0; i -= 1) {
    const block = blocks[i];
    if (block.kind === "tool" && isRunningTool(block)) {
      const cue = workCueForToolName(block.name || "");
      const state: PetState =
        cue === "searching" ? "searching" : cue === "thinking" ? "thinking" : "working";
      return { state, cue };
    }
  }
  const last = blocks[blocks.length - 1];
  if (last.kind === "text" && last.text.trim().length > 0) {
    return { state: "talking", cue: "talking" };
  }
  if (last.kind === "tool" && last.isError) {
    return { state: "error", cue: "error" };
  }
  return { state: "thinking", cue: "thinking" };
}

export interface ChatPetActivity {
  state: PetState;
  cue: WorkActivityCue | null;
  active: boolean;
}

/** Map the live Dodaios chat store state to the reactive pet's animation row and act cue. */
export function petActivityForChat(
  items: readonly TimelineItem[],
  running: boolean,
  busy: boolean,
): ChatPetActivity {
  const now = assistantNow(items);
  if (now.kind === "waiting") {
    return { state: "listening", cue: null, active: false };
  }
  if (now.kind === "working") {
    const { state, cue } = petActivityForBlocks(now.turn.blocks);
    return { state, cue, active: state === "working" || state === "thinking" || state === "searching" };
  }
  if (now.kind === "background") {
    return { state: "working", cue: "coding", active: true };
  }
  if (running || busy) {
    return { state: "working", cue: "coding", active: true };
  }
  return { state: "idle", cue: null, active: false };
}

function latestTurnOutcome(items: readonly TimelineItem[]): { id: string; status: TurnStatus } | null {
  for (let i = items.length - 1; i >= 0; i -= 1) {
    const item = items[i];
    if (item.type === "turn") return { id: item.id, status: item.status };
  }
  return null;
}

/**
 * Brief one-shot `success` or `error` transition when a watched turn finishes
 * live, so a reactive pet smoothly celebrates and settles back to `idle`.
 */
export function useChatOutcomeFlash(
  items: readonly TimelineItem[],
  enabled: boolean,
): PetState | null {
  const latest = enabled ? latestTurnOutcome(items) : null;
  const id = latest?.id ?? "";
  const status = latest?.status ?? null;
  const seenRef = useRef<{ id: string; status: TurnStatus | null }>({ id, status });
  const [flash, setFlash] = useState<"success" | "error" | null>(null);

  useEffect(() => {
    const prev = seenRef.current;
    seenRef.current = { id, status };
    if (!enabled || !id || prev.id !== id || prev.status !== "running") return;
    const outcome = status === "done" ? "success" : status === "error" ? "error" : null;
    if (!outcome) return;
    setFlash(outcome);
    const timer = window.setTimeout(() => setFlash(null), ONE_SHOT_MS[outcome]);
    return () => {
      window.clearTimeout(timer);
      setFlash(null);
    };
  }, [enabled, id, status]);

  return enabled ? flash : null;
}
