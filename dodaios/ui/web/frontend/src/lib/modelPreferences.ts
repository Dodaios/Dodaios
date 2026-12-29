import { useCallback } from "react";

import { brainValue, splitBrainValue } from "@/components/agentchat/brainValue";
import type { AgentChatCatalog } from "@/lib/agentChatApi";
import type { CuratedModel } from "@/lib/curatedModel";
import { rankModels } from "@/lib/modelRanking";
import { idList, storedValue } from "@/lib/storedValue";

/**
 * The models a person starred and the order they dragged them into, shared by
 * every model picker. Both hold picker values (provider and model together).
 */

const idLists = (stored: unknown): Record<string, string[]> =>
  stored && typeof stored === "object" && !Array.isArray(stored)
    ? Object.fromEntries(Object.entries(stored).map(([key, ids]) => [key, idList(ids)]))
    : {};

const favoriteModels = storedValue<string[]>("jarvis.chat.favoriteModels", idList);

const chatFavoritesOnly = storedValue<boolean>(
  "jarvis.chat.favoritesOnly",
  (stored) => stored === true,
);

/** Picker group (a provider's id) -> its models in the person's order. */
const modelOrder = storedValue<Record<string, string[]>>("jarvis.chat.modelOrder", idLists);

/** "provider/list" -> every model id that list has held; one provider's CLI and API lists differ. */
const knownModels = storedValue<Record<string, string[]>>("jarvis.chat.knownModels", idLists);

/**
 * Stars the models that are new on a provider's list, so the star filter does
 * not hide a release. Only for a provider the person already has stars at, and
 * where it lists several makers (OpenRouter), only for a starred maker. The
 * first list seen just sets the baseline, and an earlier version of a model
 * line gets no star. Each model is starred once: a star taken off stays off.
 */
export function noteOfferedModels(provider: string, list: string, models: CuratedModel[]): void {
  const key = `${provider}/${list}`;
  const known = knownModels.read();
  const seen = new Set(known[key]);
  const fresh = models.map((model) => model.id).filter((id) => id && !seen.has(id));
  if (!fresh.length) return;
  knownModels.write({ ...known, [key]: [...(known[key] ?? []), ...fresh] });
  if (!known[key]) return;

  // `known` is from before this list: a model is new when no list of the provider had it.
  const seenAnywhere = new Set(Object.entries(known)
    .flatMap(([other, ids]) => (other.startsWith(`${provider}/`) ? ids : [])));
  const vendors = new Map(models.map((model) => [model.id, model.vendor]));
  const makerOf = (id: string) => vendors.get(id) ?? (id.includes("/") ? id.split("/")[0] : "");
  const favorites = favoriteModels.read();
  const starredMakers = new Set(favorites.map(splitBrainValue)
    .flatMap(([owner, id]) => (owner === provider ? [makerOf(id)] : [])));
  const added = rankModels(models).current.map((model) => model.id)
    .filter((id) => id && !seenAnywhere.has(id) && starredMakers.has(makerOf(id)))
    .map((id) => brainValue(provider, id))
    .filter((value) => !favorites.includes(value));
  if (added.length) favoriteModels.write([...favorites, ...added]);
}

/** `noteOfferedModels` for each list a catalog holds itself. */
export function noteCatalogModels({ providers, models_loading }: AgentChatCatalog): void {
  // A CLI that has not answered yet shows the shipped list, which is no baseline.
  if (models_loading) return;
  for (const row of providers) {
    if (row.models_source === "curated" && row.cli_installed !== false) noteOfferedModels(row.id, row.runner, row.curated_models);
  }
}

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
