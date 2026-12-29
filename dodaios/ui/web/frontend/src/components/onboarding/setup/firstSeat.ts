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
