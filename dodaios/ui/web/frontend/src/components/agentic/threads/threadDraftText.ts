/**
 * Draft composer text per thread key (`sessionId` or `draft:<projectId>`).
 *
 * Kept outside `ThreadComposer` so entry points like the offline playground
 * can pre-fill a starter prompt without ever auto-sending it.
 */
export const threadDrafts = new Map<string, string>();

type DraftListener = (key: string, text: string) => void;
const listeners = new Set<DraftListener>();

/** Pre-fill the composer text for `key` without sending it. */
export function prefillThreadDraft(key: string, text: string): void {
  threadDrafts.set(key, text);
  for (const listener of listeners) listener(key, text);
}

/** Subscribe to external pre-fills (returns an unsubscribe cleanup). */
export function subscribeThreadDraft(listener: DraftListener): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
