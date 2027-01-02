/**
 * Events right behind an applied one wait for their shared redraw.
 *
 * Every applied event redraws the open chat, and an agent records up to 80 a
 * second. The first event shows at once; the ones behind it are applied every
 * 50 ms until the burst pauses. A replaced socket drops what it held: its
 * successor replays from the last applied seq.
 */
import type { AgentChatEvent } from "@/lib/agentChatApi";

const EVENT_BURST_MS = 50;

export interface AgentChatEventBurst {
  push(event: AgentChatEvent): void;
  flush(): void;
}

export function eventBurst(
  apply: (event: AgentChatEvent) => void,
  active: () => boolean,
  clearedSeq: () => number,
): AgentChatEventBurst {
  let held: AgentChatEvent[] = [];
  let gate: ReturnType<typeof setTimeout> | null = null;

  const flush = () => {
    const events = held;
    held = [];
    for (const event of events) {
      // Live deltas use seq 0 and are not part of the persisted history.
      if (!event.seq || event.seq >= clearedSeq()) apply(event);
    }
  };
  const openGate = () => {
    gate = null;
    if (!active()) {
      held = [];
      return;
    }
    if (!held.length) return;
    gate = setTimeout(openGate, EVENT_BURST_MS);
    flush();
  };

  return {
    push(event) {
      held.push(event);
      if (gate === null) openGate();
    },
    flush,
  };
}
