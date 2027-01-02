/**
 * Shared search-index schema for Settings search (`settingsSearch.ts`) and
 * Vite's build-time `settingsSearchIndex` virtual plugin (`vite.config.ts`).
 *
 * Keeping the group/page key paths and extractor in one module guarantees the
 * build-time sliced per-language search indexes (~45 KB each instead of
 * bundling ~1.5 MB of full locale JSON catalogs) can never drift from the
 * runtime matcher.
 */

export const SETTINGS_SEARCH_LANGUAGES = ["en", "de", "es", "pt", "zh"] as const;
export type SettingsSearchLanguage = (typeof SETTINGS_SEARCH_LANGUAGES)[number];

/**
 * Each Settings page group owns the copy used to search its controls. A group
 * lists only the copy of rows it still renders, so a hit never lands on a
 * page that does not show the setting.
 */
export const SEARCH_GROUPS = [
  { id: "languages", keys: ["language", "languages_group_title"] },
  { id: "app", keys: ["app_settings_group_title", "autostart", "appearance", "thread_columns"] },
  { id: "wake-word", keys: ["wake_word"] },
  { id: "volume", keys: ["volume"] },
  { id: "audio-devices", keys: ["audio_devices"] },
] as const;

export const SEARCH_PAGES = [
  { id: "profile", keys: ["profile_view"] },
  { id: "agent-instructions", keys: ["assistant_view"] },
  // The Control Key and the voice engine are set on the API Keys page.
  {
    id: "apikeys",
    keys: [
      "apikeys_view",
      "apikeys_voice",
      "apikeys_model",
      "apikeys_cu_model",
      "settings_view.jarvis_api",
      "settings_view.realtime_voice",
    ],
  },
  { id: "shortcuts", keys: ["shortcuts_view", "settings_view.keybinds", "settings_view.quick_switch"] },
  {
    id: "appshots",
    keys: [
      "jarvisx.kind_image", "appshots.enabled_label", "appshots.shortcut_label",
      "appshots.region_shortcut_label", "appshots.target_label", "appshots.sound_label",
      "appshots.effect_label", "appshots.try_region_button", "appshots.preview_title",
    ],
  },
  {
    id: "recordings",
    keys: [
      "settings_hub.app_recordings", "appshots.recording_title", "appshots.recording_shortcut_label",
      "appshots.recording_quality",
      "appshots.recording_resolution", "appshots.recording_fps", "appshots.recording_bitrate",
      "appshots.recording_microphone", "appshots.recording_system_audio", "appshots.recording_start",
    ],
  },
  { id: "pets", keys: ["pets"] },
  { id: "notifications", keys: ["notify"] },
  { id: "trust", keys: ["trust", "settings_view.approvals"] },
  { id: "costs", keys: ["costs_view"] },
  { id: "plugins", keys: ["plugins_view", "skills_view", "mcps_view"] },
] as const;

export type SettingsGroupId = (typeof SEARCH_GROUPS)[number]["id"];
export type SettingsPageId = (typeof SEARCH_PAGES)[number]["id"];

export interface SettingsSearchIndex {
  groups: Record<SettingsGroupId, string[]>;
  pages: Record<SettingsPageId, string[]>;
}

type LocaleTree = Record<string, unknown>;

function atPath(tree: LocaleTree | undefined, path: string): unknown {
  if (!tree) return undefined;
  return path.split(".").reduce<unknown>(
    (node, part) => (node && typeof node === "object" ? (node as LocaleTree)[part] : undefined),
    tree,
  );
}

function stringsIn(node: unknown): string[] {
  if (typeof node === "string") return [node];
  if (!node || typeof node !== "object") return [];
  return Object.values(node).flatMap(stringsIn);
}

function dedupeStrings(values: readonly string[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const value of values) {
    if (!seen.has(value)) {
      seen.add(value);
      out.push(value);
    }
  }
  return out;
}

/** Extract only the searchable group and page copy from a full locale tree. */
export function extractSettingsSearchIndex(tree: LocaleTree): SettingsSearchIndex {
  const settings = atPath(tree, "settings_view") as LocaleTree | undefined;
  const groups = {} as Record<SettingsGroupId, string[]>;
  for (const { id, keys } of SEARCH_GROUPS) {
    const raw = [
      ...keys.flatMap((key) => stringsIn(atPath(settings, key))),
      ...(id === "languages" ? stringsIn(atPath(tree, "languages_view")) : []),
    ];
    groups[id] = dedupeStrings(raw);
  }
  const pages = {} as Record<SettingsPageId, string[]>;
  for (const { id, keys } of SEARCH_PAGES) {
    pages[id] = dedupeStrings(keys.flatMap((key) => stringsIn(atPath(tree, key))));
  }
  return { groups, pages };
}
