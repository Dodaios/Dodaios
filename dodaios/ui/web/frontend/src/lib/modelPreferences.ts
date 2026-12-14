import { useCallback } from "react";

import { idList, storedValue } from "@/lib/storedValue";

/**
 * The models a person starred and the order they dragged them into, shared by
 * every model picker. Both hold picker values (provider and model together).
 */

const favoriteModels = storedValue<string[]>("jarvis.chat.favoriteModels", idList);

const chatFavoritesOnly = storedValue<boolean>(
  "jarvis.chat.favoritesOnly",
  (stored) => stored === true,
);

/** Picker group (a provider's id) -> its models in the person's order. */
const modelOrder = storedValue<Record<string, string[]>>("jarvis.chat.modelOrder", (stored) =>
  stored && typeof stored === "object" && !Array.isArray(stored)
    ? Object.fromEntries(Object.entries(stored).map(([group, ids]) => [group, idList(ids)]))
    : {});

export function useFavoriteModels(): [string[], (value: string) => void, (next: string[]) => void] {
  const favorites = favoriteModels.use();
  const toggle = useCallback((value: string) => {
    const current = favoriteModels.read();
    favoriteModels.write(current.includes(value) ? current.filter((v) => v !== value) : [...current, value]);
  }, []);
  return [favorites, toggle, favoriteModels.write];
}

export function useChatFavoritesOnly(): [boolean, () => void] {
  const active = chatFavoritesOnly.use();
  const toggle = useCallback(() => {
    chatFavoritesOnly.write(!chatFavoritesOnly.read());
  }, []);
  return [active, toggle];
}

export function useModelOrder(): {
  order: Record<string, string[]>;
  save: (group: string, ids: string[]) => void;
  /** Back to strongest first. */
  reset: (groups: string[]) => void;
} {
  const order = modelOrder.use();
  const save = useCallback((group: string, ids: string[]) => {
    modelOrder.write({ ...modelOrder.read(), [group]: ids });
  }, []);
  const reset = useCallback((groups: string[]) => {
    modelOrder.write(Object.fromEntries(Object.entries(modelOrder.read()).filter(([group]) => !groups.includes(group))));
  }, []);
  return { order, save, reset };
}

/**
 * `ranked` in the person's order. A model they never placed, such as one just
 * released, goes right after the model ranked above it. A new top model is
 * therefore first in the list, not below everything placed before it.
 */
export function applyOrder(ranked: string[], saved: string[] | undefined): string[] {
  if (!saved?.length) return ranked;
  const offered = new Set(ranked);
  const result = [...new Set(saved)].filter((id) => offered.has(id));
  const placed = new Set(result);
  ranked.forEach((id, index) => {
    if (placed.has(id)) return;
    result.splice(index === 0 ? 0 : result.indexOf(ranked[index - 1]) + 1, 0, id);
  });
  return result;
}

export type DropSide = "before" | "after";

/** `ids` with `id` moved right before or after `target`. */
export function moveBeside(ids: string[], id: string, target: string, side: DropSide): string[] {
  if (id === target || !ids.includes(id) || !ids.includes(target)) return ids;
  const next = ids.filter((entry) => entry !== id);
  next.splice(next.indexOf(target) + (side === "after" ? 1 : 0), 0, id);
  return next;
}

/**
 * `all` with the entries of `shown` in their new order. Entries that are not
 * on screen (the star filter leaves them out) keep their places.
 */
export function reorderShown(all: string[], shown: string[]): string[] {
  const moving = new Set(shown);
  const queue = shown.filter((id) => all.includes(id));
  return all.map((id) => (moving.has(id) ? queue.shift() ?? id : id));
}
