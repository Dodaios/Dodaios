import { useCallback } from "react";

import { reorderShown } from "@/lib/modelPreferences";
import { idList, storedValue } from "@/lib/storedValue";

/**
 * The order a person dragged the providers into on a model picker's rail.
 *
 * One order for every picker (front page, threads, agent cards), kept in
 * this browser only — a convenience, not a setting, so cleared storage just
 * restores the catalog's own order. Providers never placed keep their
 * catalog position relative to each other, after the placed ones.
 */

const providerOrder = storedValue<string[]>("jarvis.chat.providerOrder", idList);

/** Sorts `items` by the saved order; unplaced items follow in their own order. */
export function orderBy<T>(items: T[], idOf: (item: T) => string, saved: string[]): T[] {
  const rank = new Map(saved.map((id, index) => [id, index]));
  return items
    .map((item, index) => ({ item, index, rank: rank.get(idOf(item)) ?? saved.length + index }))
    .sort((a, b) => a.rank - b.rank)
    .map((entry) => entry.item);
}

/** Moves `id` to `target`'s place within `ids` (the rail as it is shown now). */
export function moveId(ids: string[], id: string, target: string): string[] {
  const from = ids.indexOf(id);
  const to = ids.indexOf(target);
  if (from < 0 || to < 0 || from === to) return ids;
  const next = ids.filter((entry) => entry !== id);
  next.splice(to, 0, id);
  return next;
}

/** `all` is the picker's whole list when its rail shows only a part of it. */
export function useProviderOrder(): [string[], (shown: string[], id: string, target: string, all?: string[]) => void] {
  const saved = providerOrder.use();
  const move = useCallback((shown: string[], id: string, target: string, all: string[] = shown) => {
    const moved = reorderShown(all, moveId(shown, id, target));
    // Keep the places of providers not on this rail (another picker's).
    providerOrder.write([...moved, ...providerOrder.read().filter((entry) => !moved.includes(entry))]);
  }, []);
  return [saved, move];
}
