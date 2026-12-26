/** Keep the legacy key for older clients. Wake phrases never set the boot name. */
export const ASSISTANT_NAME_CACHE_KEY = "jarvis.assistantName";
export const NEUTRAL_ASSISTANT_NAME = "Dodaios";

export function readCachedAssistantName(_fallback = NEUTRAL_ASSISTANT_NAME): string {
  return NEUTRAL_ASSISTANT_NAME;
}

/**
 * Persist the resolved name so the next boot can paint it instantly. Empty or
 * whitespace-only names are ignored (they would blank the wordmark). A blocked
 * storage (private mode) is a silent no-op — the async fetch still seeds the
 * store on that run.
 */
export function writeCachedAssistantName(name: string): void {
  try {
    const trimmed = (name || "").trim();
    if (trimmed) window.localStorage.setItem(ASSISTANT_NAME_CACHE_KEY, trimmed);
  } catch {
    // Storage disabled — non-fatal; the fetch path still seeds the store.
  }
}
