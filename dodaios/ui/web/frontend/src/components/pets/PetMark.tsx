import { useContext, useMemo, type ReactNode } from "react";
import { QueryClientContext } from "@tanstack/react-query";

import { PetSprite } from "@/components/pets/PetSprite";
import {
  petActivityForChat,
  useChatOutcomeFlash,
  useWorkingAct,
  type WorkActivityCue,
} from "@/components/pets/petWorking";
import { useActivePet } from "@/hooks/usePets";
import type { PetState } from "@/lib/petStates";
import { cn } from "@/lib/utils";
import { useAgentChatStore } from "@/store/agentChat";
import { useEventStore, type VoiceState } from "@/store/events";

/**
 * Jarvis as the app draws it: the user's chosen pet (Settings -> My Pets),
 * animated from its own sprite sheet, at any size. With no pet chosen it is
 * Gigi, the built-in default. Every in-app spot that used to show the static
 * Gigi image (sidebar, greeting, composer chip, deck header, the live line of
 * a reasoning trace) draws this instead, so picking a pet changes them all
 * at once — `PetChanged` refetches the shared query.
 *
 * `state` fixes the animation row; `reactive` follows both live voice and
 * active Dodaios chat work (listening while you talk, working/searching/thinking
 * while busy, talking while answering, and a brief success hop before settling
 * back to idle). Until the pets answer arrives the box stays empty at its final
 * size, so nothing jumps and no stand-in image flashes.
 */
export function PetMark({
  size,
  state,
  act,
  onActComplete,
  reactive = false,
  label,
  className,
}: {
  size: number;
  state?: PetState;
  /** Optional one-shot act name from `pet.acts`. */
  act?: string | null;
  /** Called when an explicit `act` finishes its final frame. */
  onActComplete?: () => void;
  reactive?: boolean;
  /** Accessible name; decorative without one. */
  label?: string;
  className?: string;
}) {
  // Outside a query client (an isolated test render, a bare preview) there
  // is no pets answer to read; the empty box keeps the layout.
  const client = useContext(QueryClientContext);
  const box = (
    <span
      aria-hidden
      data-testid="pet-mark"
      className={cn("inline-block shrink-0", className)}
      style={{ width: size, height: size }}
    />
  );
  if (!client) return box;
  return (
    <ActivePetMark
      size={size}
      state={state}
      act={act}
      onActComplete={onActComplete}
      reactive={reactive}
      label={label}
      className={className}
      fallback={box}
    />
  );
}

function ActivePetMark({
  size,
  state,
  act,
  onActComplete,
  reactive,
  label,
  className,
  fallback,
}: {
  size: number;
  state?: PetState;
  act?: string | null;
  onActComplete?: () => void;
  reactive: boolean;
  label?: string;
  className?: string;
  fallback: ReactNode;
}) {
  const pet = useActivePet();
  const voiceState = useEventStore((s) => s.voiceState);
  const followChat = reactive && state === undefined;
  const items = useAgentChatStore((s) => (followChat ? s.timeline.items : EMPTY_ITEMS));
  const sessionRunning = useAgentChatStore((s) => (followChat ? s.activeSession?.running === true : false));
  const busy = useAgentChatStore((s) => (followChat ? s.busy : false));

  const chat = useMemo(
    () => (followChat ? petActivityForChat(items, sessionRunning, busy) : IDLE_CHAT),
    [followChat, items, sessionRunning, busy],
  );
  const outcomeFlash = useChatOutcomeFlash(items, followChat && voiceState === "idle");

  // Play periodic working-act flourishes automatically on larger working pets
  // (e.g. top-center badge, assistant panel, live traces) while Dodaios or an
  // agent stays busy. Callers passing `act` (like DodaiosWorkingStatus) drive
  // their own topic-specific choreography.
  const explicitWorking = state === "working" || state === "thinking" || state === "searching";
  const autoActEnabled =
    act === undefined &&
    size >= 32 &&
    (followChat ? voiceState === "idle" && chat.active : explicitWorking);
  const autoCue: WorkActivityCue | null = followChat
    ? chat.cue
    : state === "searching"
      ? "searching"
      : state === "thinking"
        ? "thinking"
        : state === "working"
          ? "coding"
          : null;
  const autoAct = useWorkingAct(pet, autoActEnabled, autoCue);

  if (!pet) return <>{fallback}</>;

  let shown: PetState;
  if (state !== undefined) {
    shown = state;
  } else if (reactive) {
    shown = voiceState !== "idle" ? petStateForVoice(voiceState) : (chat.state !== "idle" ? chat.state : outcomeFlash ?? "idle");
  } else {
    shown = "idle";
  }

  const effectiveAct = act !== undefined ? act : autoAct.act;
  const effectiveOnActComplete = act !== undefined ? onActComplete : autoAct.onActComplete;

  return (
    <span data-testid="pet-mark" data-pet={pet.id} className={cn("inline-flex shrink-0 select-none", className)}>
      <PetSprite
        pet={pet}
        state={shown}
        act={effectiveAct}
        onActComplete={effectiveOnActComplete}
        px={size}
        label={label}
      />
    </span>
  );
}

const EMPTY_ITEMS: readonly [] = [];
const IDLE_CHAT = { state: "idle" as PetState, cue: null, active: false };

/** The pet row that mirrors what the voice is doing right now. */
export function petStateForVoice(voice: VoiceState): PetState {
  switch (voice) {
    case "listening":
      return "listening";
    case "connecting":
    case "thinking":
      // Thinking plays the working row, the same as a trace's live line.
      return "working";
    case "speaking":
      return "talking";
    case "error":
      return "error";
    case "paused":
      return "sleeping";
    default:
      return "idle";
  }
}
