/** What a turn knows about the usage limit that ended it (`dodaios/agent_chat/limit_resume.py`). */
export interface TurnLimit {
  /** When the limit resets, in epoch ms (`turn_finished.usage_limit`). */
  limitResetsAt?: number;
  /** When the thread goes on by itself after it, in epoch ms (`limit_resume`). */
  resumesAt?: number;
  /** The thread went on after it: the next message is that continuation. */
  resumed?: boolean;
}

/** On the message that continued a thread after its limit; other background work has a message of its own. */
export interface AfterLimit {
  afterLimit?: true;
}

const positive = (value: unknown): number | undefined => (typeof value === "number" && value > 0 ? value : undefined);

/** From the payload of `turn_finished`. */
export function limitOfTurn(payload: Record<string, unknown>): TurnLimit {
  const seconds = positive((payload.usage_limit as { resets_at?: unknown } | null | undefined)?.resets_at);
  return seconds ? { limitResetsAt: seconds * 1000 } : {};
}

/** From the payload of a `limit_resume` event: a wait, or its end. */
export function resumeOfTurn(payload: Record<string, unknown>): TurnLimit {
  return {
    resumesAt: payload.state === "scheduled" ? positive(payload.at_ms) : undefined,
    resumed: payload.state === "started",
  };
}

/** For a background message that follows these items. */
export function afterLimit(items: readonly { type: string; resumed?: boolean }[]): AfterLimit {
  const last = items.filter((item) => item.type === "turn" || item.type === "user").at(-1);
  return last?.type === "turn" && last.resumed ? { afterLimit: true } : {};
}
