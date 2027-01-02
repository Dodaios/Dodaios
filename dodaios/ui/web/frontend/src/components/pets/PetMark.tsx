import { useContext, type ReactNode } from "react";
import { QueryClientContext } from "@tanstack/react-query";

import { PetFigure } from "@/components/pets/PetFigure";
import { useActivePet } from "@/hooks/usePets";
import type { PetState } from "@/lib/petStates";
import { cn } from "@/lib/utils";
import { rowForVoice, type Gesture } from "@/lib/presence";
import { usePresenceShown } from "@/store/presence";

/**
 * Jarvis as the app draws it: the user's chosen pet (Settings -> My Pets),
 * animated from its own sprite sheet, at any size. With no pet chosen it is
 * Gigi, the built-in default. Every in-app spot that used to show the static
 * Gigi image (sidebar, greeting, composer chip, deck header, the live line of
 * a reasoning trace) draws this instead, so picking a pet changes them all
 * at once — `PetChanged` refetches the shared query.
 *
 * `state` fixes the animation row; `reactive` follows the assistant's
 * presence instead (store/presence: the voice, its work, the person typing,
 * coming back or away, and short gestures on top). Until the pets answer arrives the box stays empty at its final
 * size, so nothing jumps and no stand-in image flashes.
 */
export function PetMark({
  size,
  state,
  gesture,
  reactive = false,
  label,
  className,
}: {
  size: number;
  state?: PetState;
  /** A gesture to play over `state` (a reactive face takes the presence's own). */
  gesture?: Gesture | null;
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
  return <ActivePetMark size={size} state={state} gesture={gesture} reactive={reactive} label={label} className={className} fallback={box} />;
}

function ActivePetMark({
  size,
  state,
  gesture: fixedGesture,
  reactive,
  label,
  className,
  fallback,
}: {
  size: number;
  state?: PetState;
  gesture?: Gesture | null;
  reactive: boolean;
  label?: string;
  className?: string;
  fallback: ReactNode;
}) {
  const pet = useActivePet();
  const presence = usePresenceShown();
  if (!pet) return <>{fallback}</>;
  // A fixed row wins; a reactive face shows the assistant's presence, gestures included.
  const shown = state ?? (reactive ? presence.state : "idle");
  const gesture = fixedGesture !== undefined ? fixedGesture : state === undefined && reactive ? presence.gesture : null;
  return (
    <span data-testid="pet-mark" data-pet={pet.id} data-gesture={gesture ?? undefined} className={cn("inline-flex shrink-0 select-none", className)}>
      <PetFigure pet={pet} state={shown} gesture={gesture} gestureKey={presence.key} size={size} label={label} />
    </span>
  );
}

/** The pet row that mirrors what the voice is doing right now (one table: `lib/presence`). */
export const petStateForVoice = rowForVoice;
