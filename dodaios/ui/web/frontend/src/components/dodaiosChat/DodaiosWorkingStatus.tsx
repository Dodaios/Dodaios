import { memo, useContext, useEffect, useMemo, useRef, useState } from "react";
import { QueryClientContext } from "@tanstack/react-query";

import { activityOf, type Activity } from "@/components/agentchat/activity/activityModel";
import { usePacedActivity } from "@/components/agentchat/activity/usePacedActivity";
import type { ToolBlock, TurnBlock, TurnItem, WaitingAgent } from "@/components/agentchat/reduce";
import { PetMark } from "@/components/pets/PetMark";
import {
  isWaitingForAgentsText,
  petStateForBlocks,
  petStateForTurn,
} from "@/components/pets/dodaiosPetState";
import { useWorkingAct, workCueForToolName, type WorkActivityCue } from "@/components/pets/petWorking";
import { useActivePet } from "@/hooks/usePets";
import { useT } from "@/i18n";
import type { PetState } from "@/lib/petStates";
import { cn } from "@/lib/utils";
import {
  PROGRESS_PHASE_FALLBACKS,
  PROGRESS_PHASE_KEYS,
  THINK_PHASE_FALLBACKS,
  THINK_PHASE_KEYS,
  classifyDomainFromText,
  clipLabel,
  describeTool,
  extractReasoningHeadline,
  isFastAckBlock,
  isToolRunning,
  lastToolIndex,
  reasoningTopicAfter,
  translateOr,
  unwrapToolCall,
  type Translator,
} from "./workingStatusCopy";

export { extractReasoningHeadline };

export type ActivityMotionKind = PetState;

export interface ResolveLiveStatusOptions {
  /** Full turn item when available, so waitingOn / background state matches the side panel. */
  turn?: TurnItem;
  /** Optional explicit background wait targets when no TurnItem is provided. */
  waitingOn?: readonly string[];
  /** Paced activity matching `usePacedActivity(activityOf(turn))` in the side panel. */
  pacedActivity?: Activity | null;
  /** True when a trailing text block has stopped growing while the turn keeps running. */
  textSettled?: boolean;
  /** Latest user prompt (or side-thread message) used strictly for domain classification before tools arrive. */
  promptHint?: string;
}

export interface LiveStatusPresentation {
  label: string;
  petState: PetState;
  motionKind: ActivityMotionKind;
  /** True when the label is a phase fallback that benefits from gentle cycling. */
  isGenericThinking?: boolean;
}

const PHASE_CYCLE_MS = 3400;
const TEXT_SETTLE_MS = 3500;
const LABEL_EXIT_MS = 200;

function thinkingPhase(
  t: Translator,
  phaseIndex: number,
  petState: PetState,
  contextLabel?: string | null,
): LiveStatusPresentation {
  const idx = ((phaseIndex % THINK_PHASE_KEYS.length) + THINK_PHASE_KEYS.length) % THINK_PHASE_KEYS.length;
  if (idx === 0 && contextLabel) {
    return {
      label: contextLabel,
      petState,
      motionKind: petState,
      isGenericThinking: true,
    };
  }
  return {
    label: translateOr(t, THINK_PHASE_KEYS[idx], THINK_PHASE_FALLBACKS[idx]),
    petState,
    motionKind: petState,
    isGenericThinking: true,
  };
}

function progressPhase(
  t: Translator,
  phaseIndex: number,
  petState: PetState,
  contextLabel?: string | null,
): LiveStatusPresentation {
  const idx =
    ((phaseIndex % PROGRESS_PHASE_KEYS.length) + PROGRESS_PHASE_KEYS.length) %
    PROGRESS_PHASE_KEYS.length;
  if (idx === 0 && contextLabel) {
    return {
      label: contextLabel,
      petState,
      motionKind: petState,
      isGenericThinking: true,
    };
  }
  return {
    label: translateOr(t, PROGRESS_PHASE_KEYS[idx], PROGRESS_PHASE_FALLBACKS[idx]),
    petState,
    motionKind: petState,
    isGenericThinking: true,
  };
}

/**
 * Derive both the calm localized status line and the unified Dodaios Pet
 * animation state from the currently running turn's blocks.
 */
export function resolveLiveStatus(
  blocks: readonly TurnBlock[] | undefined,
  t: Translator,
  phaseIndex = 0,
  options?: ResolveLiveStatusOptions,
): LiveStatusPresentation {
  const effectiveBlocks = blocks ?? options?.turn?.blocks;
  const petState = options?.turn
    ? petStateForTurn(options.turn, options.pacedActivity)
    : petStateForBlocks(effectiveBlocks, options?.waitingOn);

  const promptDomain = options?.promptHint ? classifyDomainFromText(options.promptHint, t) : null;

  if (!effectiveBlocks || effectiveBlocks.length === 0) {
    return thinkingPhase(t, phaseIndex, petState, promptDomain);
  }

  // 1. Active running tool with concrete topic/domain wins.
  for (let i = effectiveBlocks.length - 1; i >= 0; i -= 1) {
    const block = effectiveBlocks[i];
    if (block.kind === "tool" && isToolRunning(block)) {
      return {
        label: describeTool(block, t).active,
        petState,
        motionKind: petState,
      };
    }
  }

  const latestToolIdx = lastToolIndex(effectiveBlocks);
  const last = effectiveBlocks[effectiveBlocks.length - 1];

  // 2. Actively streaming text into a bubble -> drafting status.
  //    Fast-ack confirmation bubbles, commentary bubbles, or settled interim text shift
  //    directly into context-aware thinking/progress instead of freezing on "Drafting".
  if (last.kind === "text" && last.text.trim().length > 0) {
    if (isFastAckBlock(last) || last.phase === "commentary" || options?.textSettled) {
      const ackDomain = classifyDomainFromText(last.text, t) ?? promptDomain;
      if (latestToolIdx >= 0) {
        const latestTool = effectiveBlocks[latestToolIdx] as ToolBlock;
        return progressPhase(t, phaseIndex, petState, describeTool(latestTool, t).post);
      }
      return thinkingPhase(t, phaseIndex, petState, ackDomain);
    }
    return {
      label: translateOr(t, "work_trace.status_drafting", "Drafting reply"),
      petState,
      motionKind: petState,
    };
  }

  // 3. Concise streamed reasoning headline emitted after the latest tool call.
  const headline = extractReasoningHeadline(effectiveBlocks, latestToolIdx);
  if (headline) {
    return {
      label: headline,
      petState,
      motionKind: petState,
    };
  }

  // 4. Plain-prose reasoning block (e.g. Gemini 4 Neon without bold headings): classify domain.
  const reasoningTopic = reasoningTopicAfter(effectiveBlocks, latestToolIdx, t);
  if (reasoningTopic) {
    return {
      label: reasoningTopic,
      petState,
      motionKind: petState,
    };
  }

  // 5. Recovering right after a failed tool call.
  if (last.kind === "tool" && last.isError) {
    return {
      label: translateOr(t, "work_trace.status_recovering", "Trying another way"),
      petState,
      motionKind: petState,
    };
  }

  // 6. After at least one tool has already completed, carry forward that tool's
  //    domain context on phase 0 so fast 10-500ms tool calls never flash away into
  //    generic text during the model's post-tool thinking pause.
  if (latestToolIdx >= 0) {
    const latestTool = effectiveBlocks[latestToolIdx] as ToolBlock;
    return progressPhase(t, phaseIndex, petState, describeTool(latestTool, t).post);
  }

  // 7. Initial thinking phase: lead with request domain when known, then rotate calmly.
  return thinkingPhase(t, phaseIndex, petState, promptDomain);
}

/** Convenience wrapper returning just the localized status string. */
export function resolveLiveStatusLabel(
  blocks: readonly TurnBlock[] | undefined,
  t: Translator,
  phaseIndex = 0,
  options?: ResolveLiveStatusOptions,
): string {
  return resolveLiveStatus(blocks, t, phaseIndex, options).label;
}

/** Resolve the working-act choreography cue for the currently active turn blocks. */
export function resolveWorkCue(
  blocks: readonly TurnBlock[] | undefined,
  motionKind: ActivityMotionKind,
): WorkActivityCue {
  if (motionKind === "talking") return "talking";
  if (motionKind === "error") return "error";
  if (blocks) {
    for (let i = blocks.length - 1; i >= 0; i -= 1) {
      const block = blocks[i];
      if (block.kind === "tool" && isToolRunning(block)) {
        const { rawName } = unwrapToolCall(block);
        return workCueForToolName(rawName || block.name || "");
      }
    }
  }
  if (motionKind === "searching") return "searching";
  if (motionKind === "thinking") return "thinking";
  return "coding";
}

function WorkingStatusPet({
  petState,
  workCue,
}: {
  petState: PetState;
  workCue: WorkActivityCue;
}) {
  const client = useContext(QueryClientContext);
  if (!client) {
    return <PetMark size={48} state={petState} />;
  }
  return <WorkingStatusPetWithActs petState={petState} workCue={workCue} />;
}

function WorkingStatusPetWithActs({
  petState,
  workCue,
}: {
  petState: PetState;
  workCue: WorkActivityCue;
}) {
  const pet = useActivePet();
  const active = petState === "working" || petState === "thinking" || petState === "searching";
  const { act, onActComplete } = useWorkingAct(pet, active, workCue);
  return <PetMark size={48} state={petState} act={act} onActComplete={onActComplete} />;
}

const MAX_WAITING_NAMES_CHARS = 96;
const MAX_SINGLE_AGENT_NAME_CHARS = 48;

/**
 * Format the aggregated "Waiting for agents (N): ..." status line across all
 * active waited-on agents (main turns, parked waits, and parallel side threads).
 */
export function formatWaitingForAgents(agents: readonly WaitingAgent[]): string {
  const count = agents.length;
  const names = agents.map((a) => a.name.trim()).filter(Boolean);
  if (names.length === 0) {
    return `Waiting for agents (${count})`;
  }
  if (names.length === 1) {
    return `Waiting for agents (1): ${clipLabel(names[0], MAX_SINGLE_AGENT_NAME_CHARS)}`;
  }
  const shown: string[] = [];
  let used = 0;
  for (let i = 0; i < names.length; i += 1) {
    const clipped = clipLabel(names[i], MAX_SINGLE_AGENT_NAME_CHARS);
    const sep = shown.length > 0 ? 2 : 0;
    if (shown.length > 0 && used + sep + clipped.length > MAX_WAITING_NAMES_CHARS) {
      const remaining = names.length - shown.length;
      return `Waiting for agents (${count}): ${shown.join(", ")} +${remaining} more`;
    }
    shown.push(clipped);
    used += sep + clipped.length;
  }
  return `Waiting for agents (${count}): ${shown.join(", ")}`;
}

export interface DodaiosWorkingStatusProps {
  /** Ordered blocks of the currently running turn. */
  blocks?: readonly TurnBlock[];
  /** Aggregated delegated agents currently being waited on across the chat. */
  waitingAgents?: readonly WaitingAgent[];
  /** Full turn item when available, for exact parity with the side-panel header pet. */
  turn?: TurnItem;
  /** Latest user prompt (or side-thread message) for domain-aware startup status. */
  promptHint?: string;
  /** Explicit override label (e.g. while awaiting turn start). */
  label?: string;
  className?: string;
  testId?: string;
}

/**
 * Single-line live working indicator for Dodaios Chat:
 * bare, pixel-crisp 48px animated Dodaios Pet on the left (no circular frame) +
 * smooth shimmering, context-aware activity label with gentle crossfade transitions.
 */
export const DodaiosWorkingStatus = memo(function DodaiosWorkingStatus({
  blocks,
  waitingAgents,
  turn,
  promptHint,
  label,
  className,
  testId = "dodaios-working-status",
}: DodaiosWorkingStatusProps) {
  const t = useT();
  const [phaseIndex, setPhaseIndex] = useState(0);
  const [textSettled, setTextSettled] = useState(false);

  const rawActivity = useMemo(
    () => (turn && turn.status === "running" ? activityOf(turn) : null),
    [turn],
  );
  const pacedActivity = usePacedActivity(rawActivity);

  const effectiveBlocks = blocks ?? turn?.blocks;

  // Reset phase cycling to 0 whenever the turn advances to a new tool or block so
  // each post-tool pause leads with that specific tool's domain context.
  const stepSignature = useMemo(() => {
    if (!effectiveBlocks || effectiveBlocks.length === 0) return `empty:${promptHint ?? ""}`;
    const last = effectiveBlocks[effectiveBlocks.length - 1];
    if (last.kind === "tool") return `tool:${last.callId}:${last.output === null ? "run" : "done"}`;
    if (last.kind === "text") return `text:${last.id}`;
    return `reason:${last.id}`;
  }, [effectiveBlocks, promptHint]);

  useEffect(() => {
    setPhaseIndex(0);
  }, [stepSignature]);

  const trailingTextSig = useMemo(() => {
    if (!effectiveBlocks || effectiveBlocks.length === 0) return "";
    const last = effectiveBlocks[effectiveBlocks.length - 1];
    if (
      last.kind === "text" &&
      last.text.trim().length > 0 &&
      last.phase !== "commentary" &&
      !isFastAckBlock(last)
    ) {
      return `${last.id}:${last.text.length}`;
    }
    return "";
  }, [effectiveBlocks]);

  useEffect(() => {
    setTextSettled(false);
    if (!trailingTextSig) return;
    const timer = window.setTimeout(() => {
      setTextSettled(true);
    }, TEXT_SETTLE_MS);
    return () => window.clearTimeout(timer);
  }, [trailingTextSig]);

  const status = useMemo(() => {
    const resolved = resolveLiveStatus(blocks, t, phaseIndex, {
      turn,
      pacedActivity: turn ? pacedActivity : undefined,
      textSettled,
      promptHint,
    });
    if (label && label.trim()) {
      const trimmed = label.trim();
      const petState =
        resolved.petState === "thinking" && isWaitingForAgentsText(trimmed)
          ? "working"
          : resolved.petState;
      return { ...resolved, label: trimmed, petState, motionKind: petState, isGenericThinking: false };
    }
    if (waitingAgents && waitingAgents.length > 0) {
      const waitingPet = petStateForBlocks(
        blocks,
        waitingAgents.map((a) => a.name || a.id),
      );
      return {
        label: formatWaitingForAgents(waitingAgents),
        petState: waitingPet,
        motionKind: waitingPet,
        isGenericThinking: false,
      };
    }
    return resolved;
  }, [blocks, label, waitingAgents, pacedActivity, phaseIndex, promptHint, textSettled, t, turn]);

  const workCue = useMemo(
    () => resolveWorkCue(effectiveBlocks, status.motionKind),
    [effectiveBlocks, status.motionKind],
  );

  useEffect(() => {
    if (!status.isGenericThinking) return;
    const timer = window.setInterval(() => {
      setPhaseIndex((prev) => (prev + 1) % THINK_PHASE_KEYS.length);
    }, PHASE_CYCLE_MS);
    return () => window.clearInterval(timer);
  }, [status.isGenericThinking, stepSignature]);

  // Smooth crossfade: briefly fade out the previous label while the new label enters.
  const prevLabelRef = useRef(status.label);
  const exitSeqRef = useRef(0);
  const [exiting, setExiting] = useState<{ text: string; seq: number } | null>(null);

  useEffect(() => {
    const prev = prevLabelRef.current;
    if (prev === status.label) return;
    prevLabelRef.current = status.label;
    exitSeqRef.current += 1;
    setExiting({ text: prev, seq: exitSeqRef.current });
    const timer = window.setTimeout(() => {
      setExiting(null);
    }, LABEL_EXIT_MS);
    return () => window.clearTimeout(timer);
  }, [status.label]);

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid={testId}
      data-activity-kind={status.motionKind}
      className={cn("dodaios-working-status", className)}
    >
      <span
        className="dodaios-working-pet"
        data-activity-kind={status.motionKind}
        aria-hidden
      >
        <WorkingStatusPet petState={status.petState} workCue={workCue} />
      </span>
      <span className="dodaios-status-label-slot">
        {exiting && (
          <span
            key={`exit-${exiting.seq}`}
            aria-hidden="true"
            className="dodaios-status-shimmer dodaios-status-exit"
          >
            {exiting.text}
          </span>
        )}
        <span
          key={status.label}
          className="dodaios-status-shimmer dodaios-status-enter"
          data-testid="dodaios-working-label"
        >
          {status.label}
        </span>
      </span>
    </div>
  );
});
