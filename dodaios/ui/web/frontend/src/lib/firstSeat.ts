/** What the person connected in setup: a provider id or a coding CLI's registry name. */
export interface FirstSeatPick {
  provider: string;
  model?: string;
}

/**
 * End of setup: move the still unused front-page chat to the pick, else to the
 * first provider that works on this computer. True when its seat changed.
 */
export async function seatFirstChat(pick: FirstSeatPick | null): Promise<boolean> {
  const res = await fetch("/api/agent-chat/lead/first-seat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(pick ?? {}),
    // The window stays open until this answers, but never longer than this.
    signal: AbortSignal.timeout(5000),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return ((await res.json()) as { changed: boolean }).changed;
}

/** Whether a first message would get an answer (`seat_state` in `first_seat.py`). */
export interface FirstSeat {
  state: "ready" | "unverified" | "movable" | "missing";
  /** The provider the conversation is on. */
  label: string;
}

export async function fetchFirstSeat(): Promise<FirstSeat> {
  const res = await fetch("/api/agent-chat/lead/first-seat", { cache: "no-store" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as FirstSeat;
}
