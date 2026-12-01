import { translate } from "@/i18n";
import { oauthClientFamily } from "@/views/plugins/oauthClient";
import type { Plugin } from "@/views/plugins/pluginTypes";

/** Free-text match over the fields a user actually remembers a plugin by: its
 *  name, what it does, the category it sits under, its catalog id, and the
 *  vendor family behind its OAuth client. Matching the name alone made the box
 *  near-useless — "payments" found nothing because the word only ever appears
 *  in Stripe's description, and "google" missed Gmail entirely, since the
 *  vendor's name is nowhere in "Gmail".
 *
 *  Whitespace-separated words are AND-ed, so a second word narrows the result
 *  instead of widening it. */
export function matchesQuery(plugin: Plugin, query: string): boolean {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return true;
  const haystack = [
    plugin.name,
    plugin.description,
    plugin.category,
    categoryLabel(plugin.category),
    plugin.id,
    oauthClientFamily(plugin)?.label ?? "",
  ]
    .join(" ")
    .toLowerCase();
  return words.every((word) => haystack.includes(word));
}

/** Prefix match on the fields a user types first: plugin name, catalog id,
 *  and vendor family label. A single letter such as "G" must list only the
 *  plugins starting with G in A-Z order (AA on top, AZ at the bottom) instead
 *  of every plugin whose description happens to contain that letter. */
export function matchesNamePrefix(plugin: Plugin, query: string): boolean {
  const normalized = query.trim().toLowerCase();
  if (normalized.length === 0) return true;
  const name = plugin.name.toLowerCase();
  if (name.startsWith(normalized)) return true;
  const id = plugin.id.toLowerCase();
  if (id.startsWith(normalized)) return true;
  const family = oauthClientFamily(plugin)?.label.toLowerCase() ?? "";
  if (family && family.startsWith(normalized)) return true;
  return false;
}

/** What a search box lists for `query`: the plugins whose name starts with it
 *  when any do, otherwise every plugin that mentions all its words — always
 *  A-Z, never grouped. An empty query returns the list untouched. */
export function searchPlugins(plugins: Plugin[], query: string): Plugin[] {
  const trimmed = query.trim();
  if (trimmed === "") return plugins;
  const prefixed = plugins.filter((p) => matchesNamePrefix(p, trimmed));
  const hits = prefixed.length > 0 ? prefixed : plugins.filter((p) => matchesQuery(p, trimmed));
  return [...hits].sort(sortPluginsByName);
}

/** A-Z by display name, case-insensitive. Used whenever a search query is
 *  active so "G" lists Gmail before Google Drive instead of grouping by
 *  category. */
export function sortPluginsByName(a: Plugin, b: Plugin): number {
  return a.name.localeCompare(b.name, undefined, { sensitivity: "base" });
}


/** Translation keys for the catalog's category names (dodaios/marketplace/
 *  catalog.py CATEGORY_ORDER plus the custom-connector category). The catalog
 *  value stays the identifier; an unknown category renders verbatim. */
const CATEGORY_LABEL_KEYS: Record<string, string> = {
  "Home & Devices": "plugins_category.home_devices",
  "Lists & Tasks": "plugins_category.lists_tasks",
  "Calendar & Mail": "plugins_category.calendar_mail",
  "Messaging": "plugins_category.messaging",
  "Knowledge & Reading": "plugins_category.knowledge_reading",
  "Media & Creativity": "plugins_category.media_creativity",
  "Files & Photos": "plugins_category.files_photos",
  "Developer": "plugins_category.developer",
  "Custom": "plugins_category.custom",
};

/** Display label for a catalog category in the current UI language. */
export function categoryLabel(category: string): string {
  const key = CATEGORY_LABEL_KEYS[category];
  return key ? translate(key) : category;
}
