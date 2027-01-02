import { useEffect, useRef, useState } from "react";

import type { TurnStatus } from "@/components/agentchat/reduce";
import { ONE_SHOT_MS } from "@/lib/petStates";

/**
 * A short success or error row when a turn the person watched run ends
 * (spec FR-10): only on the change from running to done or to error, seen
 * live. A turn that was already over when it was drawn, or one the person
 * stopped, plays nothing. The row holds for a pet's one-shot time.
 */
export function useTurnOutcome(id: string, status: TurnStatus): "success" | "error" | null {
  const seen = useRef<{ id: string; status: TurnStatus }>({ id, status });
  const [flash, setFlash] = useState<"success" | "error" | null>(null);

  useEffect(() => {
    const before = seen.current;
    seen.current = { id, status };
    if (before.id !== id || before.status !== "running") return;
    const outcome = status === "done" ? "success" : status === "error" ? "error" : null;
    if (!outcome) return;
    setFlash(outcome);
    const timer = window.setTimeout(() => setFlash(null), ONE_SHOT_MS[outcome]);
    return () => {
      window.clearTimeout(timer);
      setFlash(null);
    };
  }, [id, status]);

  return flash;
}
