import { memo, useContext, useEffect, useMemo, useState } from "react";
import { QueryClientContext } from "@tanstack/react-query";

import { activityOf } from "@/components/agentchat/activity/activityModel";
import { usePacedActivity } from "@/components/agentchat/activity/usePacedActivity";
import type { TurnBlock, TurnItem, WaitingAgent } from "@/components/agentchat/reduce";
import { PetSprite } from "@/components/pets/PetSprite";
import { petStateForBlocks, petStateForTurn } from "@/components/pets/dodaiosPetState";
import { petActivityForBlocks, useWorkingAct } from "@/components/pets/petWorking";
import { useActivePet } from "@/hooks/usePets";
import { useT } from "@/i18n";
import type { PetState } from "@/lib/petStates";
import type { Pet } from "@/lib/petsApi";
import { cn } from "@/lib/utils";
import acts from "../../../../../pets/builtin/dodaios/acts.png?inline";
import manifest from "../../../../../pets/builtin/dodaios/pet.json";
import sheet from "../../../../../pets/builtin/dodaios/sheet.png?inline";

// The official chat pet must paint even before the pets query resolves. Ship
// both small strips with the chat chunk so an act never waits on the network.
const pet = { ...manifest, sheet_url: sheet, acts_sheet_url: acts };
const MIN_READ_MS = 1400;

// A single model update often covers several calls and their results. Keep it
// through the whole group, including pauses, until the next caption or turn end.
function taskCaption(blocks: readonly TurnBlock[] | undefined, current?: string): string {
  for (let i = (blocks?.length ?? 0) - 1; i >= 0; i--) {
    const block = blocks?.[i];
    if (block?.kind === "tool" && block.progressCaption) {
      if (block.isError && (!current || current === block.progressCaption)) return "";
      return current || block.progressCaption;
    }
  }
  return current ?? "";
}

function Caption({ next }: { next: string }) {
  const [shown, setShown] = useState(() => ({ text: next, since: Date.now() }));

  useEffect(() => {
    if (next === shown.text) return;
    const remaining = shown.text && next ? Math.max(0, MIN_READ_MS - (Date.now() - shown.since)) : 0;
    const timer = window.setTimeout(() => {
      setShown({ text: next, since: Date.now() });
    }, remaining);
    return () => window.clearTimeout(timer);
  }, [next, shown]);

  return (
    <span className="dodaios-status-label-slot">
      <span
        key={shown.text}
        className="dodaios-status-shimmer dodaios-status-enter"
        data-testid="dodaios-working-label"
      >
        {shown.text}
      </span>
    </span>
  );
}

interface Motion {
  state: PetState;
  cue: ReturnType<typeof petActivityForBlocks>["cue"];
}

function WorkingPet({ state, cue, metadata }: Motion & { metadata?: Pet | null }) {
  // Honour the same live timings as other placements. Keep the two bundled
  // sheets paired with their own layout until the matching manifest arrives.
  const source = useMemo(() => {
    if (!metadata) return pet;
    if (metadata.id !== pet.id) return metadata;
    return { ...pet, animations: metadata.animations };
  }, [metadata]);
  const active = state === "working" || state === "thinking" || state === "searching";
  const { act, onActComplete } = useWorkingAct(source, active, cue);
  return <PetSprite pet={source} state={state} act={act} onActComplete={onActComplete} px={48} />;
}

function SyncedPet(props: Motion) {
  const metadata = useActivePet();
  return <WorkingPet {...props} metadata={metadata} />;
}

export interface DodaiosWorkingStatusProps {
  blocks?: readonly TurnBlock[];
  waitingAgents?: readonly WaitingAgent[];
  turn?: TurnItem;
  className?: string;
  testId?: string;
}

/** Only an active reply animates the pet. A delegation can outlive that reply. */
export const DodaiosWorkingStatus = memo(function DodaiosWorkingStatus({
  blocks,
  waitingAgents,
  turn,
  className,
  testId = "dodaios-working-status",
}: DodaiosWorkingStatusProps) {
  const t = useT();
  const rawActivity = useMemo(
    () => (turn?.status === "running" ? activityOf(turn) : null),
    [turn],
  );
  const paced = usePacedActivity(rawActivity);
  const steps = blocks ?? turn?.blocks;
  const waiting = waitingAgents?.length ?? 0;
  const PetView = useContext(QueryClientContext) ? SyncedPet : WorkingPet;

  if (waiting) {
    return (
      <div role="status" data-testid={testId} className={cn("text-xs text-muted-foreground", className)}>
        {t("work_trace.status_waiting_agents")} (<span data-testid="dodaios-wait-count">{waiting}</span>)
      </div>
    );
  }
  if (turn && turn.status !== "running") return null;

  const state = turn ? petStateForTurn(turn, paced) : petStateForBlocks(steps);
  const { cue } = petActivityForBlocks(steps);
  return (
    <div
      role="status"
      aria-live="polite"
      data-testid={testId}
      data-activity-kind={state}
      className={cn("dodaios-working-status", className)}
    >
      <span className="dodaios-working-pet" data-testid="pet-mark" aria-hidden>
        <PetView state={state} cue={cue} />
      </span>
      <Caption key={turn?.id ?? testId} next={taskCaption(steps, turn?.progressCaption)} />
    </div>
  );
});
