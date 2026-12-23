import { createContext, memo, useContext, useMemo } from "react";
import { stopActivity } from "@/lib/agentActivityApi";
import { LiveActivities } from "./LiveActivities";
import { activityInfo, liveActivities } from "./liveActivityModel";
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
  const disconnected = offline ?? turn.networkNotices?.at(-1)?.kind === "network_waiting";
  const activities = useMemo(() => turn.status === "running" ? liveActivities(turn, disconnected) : [], [turn, disconnected]);
  const viewKey = session ? JSON.stringify([session, turn.id]) : undefined;
  return activities.length ? <LiveActivities key={viewKey ?? turn.id} viewKey={viewKey} activities={activities} info={activityInfo(turn)}
    onStop={session && !disconnected ? id => stopActivity(session, turn.id, id) : undefined} onOpenAgent={onOpenAgent} /> : null;
});
