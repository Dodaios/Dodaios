import { useCallback, useState } from "react";
import { OctagonX } from "lucide-react";

import { fill, useT } from "@/i18n";
import { stopAllAgentChatTurns } from "@/lib/chatTopicsApi";
import { useAgentChatStore, useAgentSessionStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";

/**
 * Global emergency STOP control rendered in the TopBar whenever any agent-chat
 * turn is running on either the front-page assistant or Agentic IDE surface.
 */
export function EmergencyStopButton() {
  const t = useT();
  const pushToast = useEventStore((s) => s.pushToast);
  const jarvisRunning = useAgentChatStore(
    (s) => s.activeSession?.running === true || s.sessions.some((row) => row.running === true),
  );
  const ideRunning = useAgentSessionStore(
    (s) => s.activeSession?.running === true || s.sessions.some((row) => row.running === true),
  );
  const [stopping, setStopping] = useState(false);

  const handleStopAll = useCallback(async () => {
    if (stopping) return;
    setStopping(true);
    try {
      const { stopped } = await stopAllAgentChatTurns("topbar");
      void useAgentChatStore.getState().loadSessions();
      void useAgentSessionStore.getState().loadSessions();
      if (stopped > 0) {
        pushToast("info", fill(t("topbar.emergency_stop_done"), { count: String(stopped) }));
      } else {
        pushToast("info", t("topbar.emergency_stop_none"));
      }
    } catch {
      pushToast("error", t("topbar.emergency_stop_failed"));
    } finally {
      setStopping(false);
    }
  }, [stopping, pushToast, t]);

  if (!jarvisRunning && !ideRunning) return null;

  return (
    <button
      type="button"
      data-testid="emergency-stop-button"
      disabled={stopping}
      onClick={() => void handleStopAll()}
      title={t("topbar.emergency_stop_hint")}
      aria-label={t("topbar.emergency_stop_hint")}
      className="mr-1 inline-flex h-6 shrink-0 items-center gap-1 rounded-md bg-destructive px-2 text-xs font-semibold text-destructive-foreground transition-opacity hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
    >
      <OctagonX className="h-3.5 w-3.5" aria-hidden />
      <span>{stopping ? t("topbar.emergency_stop_stopping") : t("topbar.emergency_stop")}</span>
    </button>
  );
}
