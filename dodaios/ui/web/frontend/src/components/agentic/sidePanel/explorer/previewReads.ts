import { fetchWorkspaceFiles, type WorkspaceFilesResponse } from "@/lib/agenticIdeApi";
import { fetchWorkspaceChanges, type WorkspaceChanges } from "./explorerApi";

const MAX_WORKSPACES = 6;
// How old a listing may be and still be painted while the new one is read.
// Every open reads again, so an old listing is on screen for one round trip.
// At 15 s, coming back to Files after a short look elsewhere showed "Loading"
// in place of the tree for that round trip (1 s measured at 1 s latency).
const MAX_AGE_MS = 10 * 60_000;
const MAX_ROWS = 1500;

interface Entry<T> {
  value?: T;
  time?: number;
  pending?: Promise<T>;
}

/** Share only root listings and git summaries, never file contents.
 * Reopening paints a recent snapshot immediately and still revalidates it.
 * A refresh after editing supersedes any read started before the change. */
export function recentReads<T>(fetch: (id: string) => Promise<T>, cacheable: (value: T) => boolean) {
  const entries = new Map<string, Entry<T>>();
  const keyOf = (id: string, root: string) => JSON.stringify([id, root]);
  function peek(id: string, root: string) {
    const entry = entries.get(keyOf(id, root));
    if (entry?.time === undefined || performance.now() - entry.time > MAX_AGE_MS) return;
    return entry.value;
  }
  function load(id: string, root: string, force = false): Promise<T> {
    const key = keyOf(id, root);
    const previous = entries.get(key);
    if (!force && previous?.pending) return previous.pending;
    const entry: Entry<T> = force ? {} : { value: previous?.value, time: previous?.time };
    entries.delete(key);
    entries.set(key, entry);
    if (entries.size > MAX_WORKSPACES) entries.delete(entries.keys().next().value!);
    entry.pending = fetch(id).then((value) => {
      if (cacheable(value)) {
        entry.value = value;
        entry.time = performance.now();
      } else if (entries.get(key) === entry) {
        entries.delete(key);
      }
      return value;
    }).catch((error: unknown) => {
      if (entries.get(key) === entry) entries.delete(key);
      throw error;
    }).finally(() => { entry.pending = undefined; });
    return entry.pending;
  }
  return { peek, load };
}

export const rootReads = recentReads<WorkspaceFilesResponse>(
  (id) => fetchWorkspaceFiles(id, ""),
  (result) => !result.error && result.entries.length <= MAX_ROWS,
);
export const changeReads = recentReads<WorkspaceChanges>(
  (id) => fetchWorkspaceChanges(id),
  (result) => result.available && result.files.length <= MAX_ROWS,
);
