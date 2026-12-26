import { activityOf, type Activity, type ActivityFamily } from "@/components/agentchat/activity/activityModel";
import { waitsInBackground, type TurnBlock, type TurnItem } from "@/components/agentchat/reduce";
import type { AssistantNow } from "@/components/home/assistantNow";
import { petStateForVoice } from "@/components/pets/PetMark";
import type { PetState } from "@/lib/petStates";
import type { VoiceState } from "@/store/events";

const WAITING_FOR_AGENTS_RE = /\bwaiting\s+for\s+agents?\b|\bwartet?\s+auf\s+agent/i;

/**
 * Map a turn activity verb family to the Dodaios Pet sprite-sheet row.
 *
 * Single source of truth shared by the assistant side-panel header
 * (`PanelStatus`) and the bottom chat working-status bar
 * (`DodaiosWorkingStatus`).
 */
export function petStateForFamily(family: ActivityFamily): PetState {
  switch (family) {
    case "thinking":
      return "thinking";
    case "composing":
      return "talking";
    case "searching":
    case "reading":
    case "browsing":
    case "recalling":
      return "searching";
    case "waiting":
      return "listening";
    default:
      return "working";
  }
}

/** True when a status/reasoning line indicates waiting on background agents. */
export function isWaitingForAgentsText(text: string): boolean {
  return WAITING_FOR_AGENTS_RE.test(text);
}

function latestReasoningWaitsForAgents(blocks: readonly TurnBlock[]): boolean {
  for (let i = blocks.length - 1; i >= 0; i -= 1) {
    const block = blocks[i];
    if (block.kind === "reasoning") {
      return isWaitingForAgentsText(block.text || "");
    }
    if (block.kind === "tool" || (block.kind === "text" && block.text.trim())) {
      return false;
    }
  }
  return false;
}

/**
 * Resolve the Dodaios Pet animation state for a single turn.
 *
 * Keeps both Pet placements (side-panel header and bottom chat working-status
 * bar) on the exact same state machine for working, searching, talking,
 * thinking, waiting on the user, waiting for background agents, error
 * recovery, and idle.
 */
export function petStateForTurn(turn: TurnItem, pacedActivity?: Activity | null): PetState {
  if (waitsInBackground(turn)) {
    return "working";
  }
  if (turn.status !== "running") {
    return (turn.background ?? []).length > 0 ? "working" : "idle";
  }
  const step = pacedActivity !== undefined ? pacedActivity : activityOf(turn);
  if (!step) return "thinking";
  if (step.family === "thinking") {
    const last = turn.blocks[turn.blocks.length - 1];
    if (last?.kind === "tool" && last.isError && last.output !== null) {
      return "error";
    }
    if (latestReasoningWaitsForAgents(turn.blocks)) {
      return "working";
    }
  }
  return petStateForFamily(step.family);
}

/**
 * Resolve the Dodaios Pet animation state when only a turn's blocks (and
 * optional `waitingOn` list) are available.
 */
export function petStateForBlocks(
  blocks: readonly TurnBlock[] | undefined,
  waitingOn?: readonly string[],
): PetState {
  const syntheticTurn: TurnItem = {
    type: "turn",
    id: "live",
    provider: "",
    model: "",
    effort: "",
    runner: "",
    status: "running",
    blocks: blocks ? [...blocks] : [],
    startedMs: 0,
    durationMs: null,
    usage: null,
    liveUsage: null,
    costUsd: null,
    error: null,
    ...(waitingOn && waitingOn.length > 0 ? { waitingOn: [...waitingOn] } : {}),
  };
  return petStateForTurn(syntheticTurn);
}

export interface AssistantPetContext {
  connected: boolean;
  bootWarming: boolean;
  onCall: boolean;
  voiceState: VoiceState;
  now: AssistantNow;
  step?: Activity | null;
  onStage?: boolean;
  listedRunning?: boolean;
  flash?: PetState | null;
}

/**
 * Resolve the Dodaios Pet animation state from the overall assistant status.
 */
export function petStateForAssistantNow({
  connected,
  bootWarming,
  onCall,
  voiceState,
  now,
  step,
  onStage = true,
  listedRunning = false,
  flash = null,
}: AssistantPetContext): PetState {
  if (!connected) {
    return bootWarming ? "idle" : "sleeping";
  }
  if (onCall) {
    return petStateForVoice(voiceState);
  }
  if (now.kind === "waiting") return "listening";
  if (now.kind === "working") return petStateForTurn(now.turn, step);
  if (now.kind === "background") return "working";
  if (!onStage && listedRunning) return "working";
  return flash ?? "idle";
}
