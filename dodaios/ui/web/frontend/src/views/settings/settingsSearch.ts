import en from "@/i18n/locales/en.json";
import de from "@/i18n/locales/de.json";
import es from "@/i18n/locales/es.json";
import { uiDictionary, type UiLanguage } from "@/i18n";

type LocaleTree = Record<string, unknown>;

// Chinese is not bundled here: its dictionary is large and only loads when
// someone picks it, so search reads the resident copy the i18n store holds.
const LOCALES: Partial<Record<UiLanguage, LocaleTree>> = { en, de, es };
const localeTree = (language: UiLanguage): LocaleTree => LOCALES[language] ?? uiDictionary(language);

/**
 * Each Settings page group owns the copy used to search its controls. A group
 * lists only the copy of rows it still renders, so a hit never lands on a
 * page that does not show the setting.
 */
const SEARCH_GROUPS = [
  { id: "languages", keys: ["language", "languages_group_title"] },
  { id: "app", keys: ["app_settings_group_title", "autostart", "appearance", "look", "background_agents"] },
  { id: "system-prompt", keys: ["system_prompt"] },
  { id: "agent-briefs", keys: ["agent_briefs"] },
  { id: "approvals", keys: ["approvals"] },
  { id: "node-live", keys: ["node_live"] },
  { id: "self-build", keys: ["self_build"] },
  { id: "wake-word", keys: ["wake_word"] },
  { id: "volume", keys: ["volume"] },
  { id: "audio-devices", keys: ["audio_devices"] },
  { id: "music", keys: ["music", "music_group_title"] },
  { id: "more", keys: ["rows.toasts_title", "rows.toasts_description"] },
  { id: "overlay-taskbar", keys: ["overlay_style", "bar_size", "overlay_taskbar_group_title"] },
] as const;

const SEARCH_PAGES = [
  { id: "profile", keys: ["profile_view"] },
  { id: "agent-instructions", keys: ["assistant_view"] },
  // The Control Key and the voice engine are set on the API Keys page.
  {
    id: "apikeys",
    keys: ["apikeys_view", "apikeys_voice", "apikeys_model", "apikeys_cu_model", "settings_view.jarvis_api", "settings_view.realtime_voice"],
  },
  { id: "appshots", keys: ["appshots"] },
  { id: "shortcuts", keys: ["shortcuts_view", "settings_view.keybinds", "settings_view.quick_switch"] },
  { id: "pets", keys: ["pets"] },
  { id: "designs", keys: ["designs"] },
  { id: "phone", keys: ["mobile.settings"] },
  { id: "notifications", keys: ["notify"] },
  { id: "trust", keys: ["trust"] },
  { id: "costs", keys: ["costs_view"] },
  { id: "feedback", keys: ["feedback"] },
] as const;

export interface SettingsOptionMatch {
  id: string;
  label: string;
  detail?: string;
}

function normalize(value: string): string {
  return value.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

function atPath(tree: LocaleTree, path: string): unknown {
  return path.split(".").reduce<unknown>((node, part) =>
    node && typeof node === "object" ? (node as LocaleTree)[part] : undefined, tree);
}

function stringsIn(node: unknown): string[] {
  if (typeof node === "string") return [node];
  if (!node || typeof node !== "object") return [];
  return Object.values(node).flatMap(stringsIn);
}

function matchingCopy(tree: LocaleTree, keys: readonly string[], needle: string): string[] {
  return keys.flatMap((key) => stringsIn(atPath(tree, key)))
    .filter((value) => normalize(value).includes(needle));
}

function shortDetail(matches: string[], label: string): string | undefined {
  const detail = matches.filter((value) => value !== label)
    .sort((a, b) => a.length - b.length)[0];
  return detail && detail.length <= 100 ? detail : undefined;
}

/** Search localized option copy, not just the ten Settings tab names. */
export function searchSettingsOptions(
  language: UiLanguage,
  query: string,
  translate: (key: string) => string,
): SettingsOptionMatch[] {
  const needle = normalize(query.trim());
  if (!needle) return [];
  const locale = localeTree(language);
  const settings = atPath(locale, "settings_view") as LocaleTree;

  return SEARCH_GROUPS.flatMap(({ id, keys }) => {
    const navKey = `settings_view.nav.${id.replaceAll("-", "_")}`;
    const rawLabel = translate(navKey);
    const label =
      rawLabel !== navKey
        ? rawLabel
        : id === "agent-briefs"
          ? translate("settings_view.agent_briefs.title")
          : rawLabel;
    const matches = [
      ...matchingCopy(settings, keys, needle),
      ...(id === "languages" ? matchingCopy(locale, ["languages_view"], needle) : []),
    ];
    if (!normalize(label).includes(needle) && matches.length === 0) return [];
    // Prefer a control label to a long explanation or a saved-state toast.
    return [{ id, label, detail: shortDetail(matches, label) }];
  });
}

/** Search the other Settings pages' localized field copy. */
export function searchSettingsPages(
  language: UiLanguage,
  query: string,
  translate: (key: string) => string,
) {
  const needle = normalize(query.trim());
  if (!needle) return [];
  const locale = localeTree(language);

  return SEARCH_PAGES.flatMap(({ id, keys }) => {
    const labelKey =
      id === "agent-instructions"
        ? "nav.agent_instructions"
        : id === "trust"
          ? "trust.nav"
          : `nav.${id}`;
    const label = translate(labelKey);
    const matches = matchingCopy(locale, keys, needle);
    if (!normalize(label).includes(needle) && matches.length === 0) return [];
    return [{ id, label, detail: shortDetail(matches, label) }];
  });
}
