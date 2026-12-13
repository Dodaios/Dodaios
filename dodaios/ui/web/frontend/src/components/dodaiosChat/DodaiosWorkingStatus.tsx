import { memo, useContext, useEffect, useMemo, useState } from "react";
import { QueryClientContext } from "@tanstack/react-query";

import { activityOf } from "@/components/agentchat/activity/activityModel";
import { usePacedActivity } from "@/components/agentchat/activity/usePacedActivity";
import type { ToolBlock, TurnBlock, TurnItem, WaitingAgent } from "@/components/agentchat/reduce";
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

function latestAction(blocks?: readonly TurnBlock[]): ToolBlock | undefined {
  for (let i = (blocks?.length ?? 0) - 1; i >= 0; i--) {
    const block = blocks?.[i];
    if (block?.kind === "tool") return block;
    if (block?.kind === "text" && block.text.trim() && !block.id.startsWith("fast-ack-")) break;
  }
}

// A burst can replace a pending caption, never build a backlog. Let even a
// sub-frame action be read once, then retire it when its result has arrived.
function Caption({ action }: { action?: ToolBlock }) {
  const next = action?.isError ? "" : action?.progressCaption ?? "";
  const done = action?.output !== null;
  const [shown, setShown] = useState(() => ({ text: next, since: Date.now(), retired: "" }));

  useEffect(() => {
    const id = action?.callId ?? "";
    if (done && shown.retired === id && !shown.text) return;
    if (next === shown.text && (!done || !next)) return;
    const remaining = shown.text ? Math.max(0, MIN_READ_MS - (Date.now() - shown.since)) : 0;
    const timer = window.setTimeout(() => {
      const retire = done && next === shown.text;
      setShown({ text: retire ? "" : next, since: Date.now(), retired: retire ? id : "" });
    }, remaining);
    return () => window.clearTimeout(timer);
  }, [next, done, shown, action?.callId]);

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
  /** Older chat views may still pass this. Never use prompt text as a caption. */
  promptHint?: string;
  blocks?: readonly TurnBlock[];
  waitingAgents?: readonly WaitingAgent[];
  turn?: TurnItem;
  className?: string;
  testId?: string;
}

/** Motion follows the shared activity state. Only the model supplies copy. */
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
  const state = waiting ? "working" : turn ? petStateForTurn(turn, paced) : petStateForBlocks(steps);
  const PetView = useContext(QueryClientContext) ? SyncedPet : WorkingPet;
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
      {waiting ? (
        <span data-testid="dodaios-wait-count" aria-label={t("work_trace.status_waiting_agents")}>
          {waiting}
        </span>
      ) : (
        <Caption key={turn?.id ?? testId} action={latestAction(steps)} />
      )}
    </div>
  );
});
