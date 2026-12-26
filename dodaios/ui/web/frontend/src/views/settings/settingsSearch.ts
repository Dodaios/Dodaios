import { useEffect, useSyncExternalStore } from "react";
import initialIndexes from "virtual:settings-search-index/initial";
import type { UiLanguage } from "@/i18n";
import {
  SEARCH_GROUPS,
  SEARCH_PAGES,
  type SettingsSearchIndex,
} from "./settingsSearchKeys";

const LOADED_INDEXES: Partial<Record<UiLanguage, SettingsSearchIndex>> = {
  ...initialIndexes,
};

const INDEX_LOADERS: Record<UiLanguage, () => Promise<{ default: SettingsSearchIndex }>> = {
  en: () => import("virtual:settings-search-index/en"),
  de: () => import("virtual:settings-search-index/de"),
  es: () => import("virtual:settings-search-index/es"),
  pt: () => import("virtual:settings-search-index/pt"),
  zh: () => import("virtual:settings-search-index/zh"),
};

const INFLIGHT = new Map<UiLanguage, Promise<void>>();
const LISTENERS = new Set<() => void>();
let revision = 0;

function notify(): void {
  revision += 1;
  for (const listener of LISTENERS) listener();
}

function subscribe(listener: () => void): () => void {
  LISTENERS.add(listener);
  return () => {
    LISTENERS.delete(listener);
  };
}

function getRevision(): number {
  return revision;
}

/**
 * Load the compact Settings search index for `language` on demand.
 * Idempotent and deduplicated; English is resident upfront as fallback.
 */
export function loadSettingsSearchLocale(language: UiLanguage): Promise<void> {
  if (LOADED_INDEXES[language]) return Promise.resolve();
  const existing = INFLIGHT.get(language);
  if (existing) return existing;
  const pending = INDEX_LOADERS[language]()
    .then((mod) => {
      LOADED_INDEXES[language] = mod.default;
      notify();
    })
    .catch((error: unknown) => {
      INFLIGHT.delete(language);
      console.warn(`Settings search index (${language}) could not be loaded`, error);
    });
  INFLIGHT.set(language, pending);
  return pending;
}

/**
 * Ensure the active UI language's compact Settings search index is resident
 * and re-render the caller as soon as an on-demand language index arrives.
 */
export function useSettingsSearchLocale(language: UiLanguage): number {
  const rev = useSyncExternalStore(subscribe, getRevision, getRevision);
  useEffect(() => {
    void loadSettingsSearchLocale(language);
  }, [language]);
  return rev;
}

function indexFor(language: UiLanguage): SettingsSearchIndex | undefined {
  const hit = LOADED_INDEXES[language];
  if (hit) return hit;
  // Trigger on-demand hydration when a non-English language is queried directly.
  void loadSettingsSearchLocale(language);
  return LOADED_INDEXES.en;
}

export interface SettingsOptionMatch {
  id: string;
  label: string;
  detail?: string;
}

function normalize(value: string): string {
  return value.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

function matchingCopy(strings: readonly string[] | undefined, needle: string): string[] {
  if (!strings || strings.length === 0) return [];
  return strings.filter((value) => normalize(value).includes(needle));
}

function shortDetail(matches: string[], label: string): string | undefined {
  const detail = matches
    .filter((value) => value !== label)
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
  const index = indexFor(language);
  if (!index) return [];

  return SEARCH_GROUPS.flatMap(({ id }) => {
    const label = translate(`settings_view.nav.${id.replaceAll("-", "_")}`);
    const matches = matchingCopy(index.groups[id], needle);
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
  const index = indexFor(language);
  if (!index) return [];

  return SEARCH_PAGES.flatMap(({ id }) => {
    const labelKey =
      id === "agent-instructions"
        ? "nav.agent_instructions"
        : id === "trust"
          ? "trust.nav"
          : `nav.${id}`;
    const label = translate(labelKey);
    const matches = matchingCopy(index.pages[id], needle);
    if (!normalize(label).includes(needle) && matches.length === 0) return [];
    return [{ id, label, detail: shortDetail(matches, label) }];
  });
}
