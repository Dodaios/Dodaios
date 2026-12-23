import { createContext, memo, useContext, useMemo } from "react";
import { stopActivity } from "@/lib/agentActivityApi";
import { LiveActivities } from "./LiveActivities";
import { liveActivities } from "./liveActivityModel";
import type { TurnItem } from "./reduce";

export const ActivitySession = createContext<string | null>(null);

export const TurnActivities = memo(function TurnActivities({ turn, offline, onOpenAgent, sessionId }: {
  turn: TurnItem;
  offline?: boolean;
  sessionId?: string | null;
  onOpenAgent?: (id: string) => void;
}) {
  const chatSession = useContext(ActivitySession);
  const session = sessionId ?? chatSession;
  const activities = useMemo(() => liveActivities(turn, offline), [turn, offline]);
  return activities.length ? <LiveActivities key={turn.id} activities={activities}
    onStop={session && !offline && turn.status === "running" ? id => stopActivity(session, turn.id, id) : undefined} onOpenAgent={onOpenAgent} /> : null;
});
