/**
 * In-house i18n for the desktop app.
 *
 * The small Zustand implementation avoids a framework dependency. Only the
 * `core` English partition (~62 KB) rides in the startup bundle; the remaining
 * namespaces are sliced into topic-scoped lazy partitions by Vite's
 * `localeSplitter` plugin and load on demand for the active language only.
 *
 * Usage:
 *   import { useT } from "@/i18n";
 *   const t = useT();
 *   <span>{t("nav.skills")}</span>
 *
 *   import { useUiLanguage, setUiLanguage } from "@/i18n";
 *   const lang = useUiLanguage();      // "en" | "de" | "es" | "zh" | "pt"
 *   setUiLanguage("de");               // updates reactively when loaded
 *
 * STT recognition language (what Whisper transcribes the spoken voice INTO) is
 * its own setting, distinct from the UI and the reply language:
 *   useSttLanguage(), setSttLanguage("auto" | "en" | "de" | "es")
 */
import { useCallback, useEffect } from "react";
import { create } from "zustand";
import enCoreJson from "virtual:i18n-partition/core/en";
import { useEventStore } from "@/store/events";
import {
  classifyLocaleNamespace,
  type DeferredLocalePartition,
} from "./localePartitions";

export type UiLanguage = "en" | "de" | "es" | "zh" | "pt";
// "auto" mirrors the user's input language; the rest hard-pin the reply language.
// Mirrors dodaios/i18n/locales.py::REPLY_LANGUAGE_CHOICES (single source of truth).
// French is a reply language only: the interface is not translated into it.
export type ReplyLanguage = "auto" | "en" | "de" | "es" | "pt" | "fr";
// Live-caption display language, separate from spoken reply language ("same" follows speech).
export type SubtitleLanguage = "same" | "en" | "de" | "es" | "pt" | "fr" | "zh";
// "auto" lets the recogniser detect the spoken language per utterance (the
// default); a concrete code forces what it transcribes into. Deliberately a
// plain string, not a union: the accepted set is every language the recogniser
// understands (jarvis/core/config.py::RECOGNITION_LANGUAGE_CHOICES) and the
// backend ships it with the GET response, so a hand-mirrored union here would be
// the classic drift trap (AP-4) — and a short one would silently reject a
// perfectly valid language the backend accepts.
export type SttLanguage = string;

// The choices shown until the backend's list arrives. Kept tiny on purpose: it
// is a placeholder for one render, not a second source of truth.
const STT_FALLBACK_OPTIONS: readonly string[] = ["auto"];

const REPLY_LANGUAGE_ENDPOINT = "/api/settings/reply-language";
const SUBTITLE_LANGUAGE_ENDPOINT = "/api/settings/subtitle-language";
const UI_LANGUAGE_ENDPOINT = "/api/settings/ui-language";
const STT_LANGUAGE_ENDPOINT = "/api/settings/stt-language";
const REPLY_VALUES: readonly ReplyLanguage[] = ["auto", "en", "de", "es", "pt", "fr"];
const SUBTITLE_VALUES: readonly SubtitleLanguage[] = ["same", "en", "de", "es", "pt", "fr", "zh"];

export function normalizeUiLanguage(v: unknown): UiLanguage | null {
  if (typeof v !== "string") return null;
  const primary = v.trim().toLowerCase().replace(/_/g, "-").split("-", 1)[0];
  return isUiLanguage(primary) ? primary : null;
}

export function isUiLanguage(v: unknown): v is UiLanguage {
  return v === "en" || v === "de" || v === "es" || v === "zh" || v === "pt";
}

function normalizeReplyLanguage(v: unknown): ReplyLanguage | null {
  if (typeof v !== "string") return null;
  const raw = v.trim().toLowerCase();
  if (raw === "auto") return "auto";
  const primary = raw.replace(/_/g, "-").split("-", 1)[0];
  return isReplyLanguage(primary) ? primary : null;
}

function isReplyLanguage(v: unknown): v is ReplyLanguage {
  return typeof v === "string" && (REPLY_VALUES as readonly string[]).includes(v);
}

export function normalizeSubtitleLanguage(v: unknown): SubtitleLanguage | null {
  if (typeof v !== "string") return null;
  const raw = v.trim().toLowerCase();
  if (raw === "same" || raw === "auto" || raw === "off" || raw === "none") return "same";
  const primary = raw.replace(/_/g, "-").split("-", 1)[0];
  return (SUBTITLE_VALUES as readonly string[]).includes(primary)
    ? (primary as SubtitleLanguage)
    : null;
}

// A shape check, not a membership check: the authoritative set lives on the
// backend and is fetched, so anything that looks like a language code is kept.
const STT_CODE_RE = /^[a-z]{2,3}(-[a-z0-9]{2,8})*$/i;

function isSttLanguage(v: unknown): v is SttLanguage {
  return typeof v === "string" && (v === "auto" || STT_CODE_RE.test(v));
}

const RESOURCES: Record<UiLanguage, Record<string, unknown>> = {
  en: enCoreJson,
  de: enCoreJson,
  es: enCoreJson,
  zh: enCoreJson,
  pt: enCoreJson,
};

type LazyUiLanguage = Exclude<UiLanguage, "en">;

const UI_LOCALE_LOADERS: Record<LazyUiLanguage, () => Promise<unknown>> = {
  de: () => import("virtual:i18n-partition/core/de"),
  es: () => import("virtual:i18n-partition/core/es"),
  zh: () => import("virtual:i18n-partition/core/zh"),
  pt: () => import("virtual:i18n-partition/core/pt"),
};
const UI_LOCALE_PROMISES: Partial<Record<LazyUiLanguage, Promise<void>>> = {};

const DEFERRED_PARTITION_LOADERS: Record<
  DeferredLocalePartition,
  Record<UiLanguage, () => Promise<unknown>>
> = {
  ide: {
    en: () => import("virtual:i18n-partition/ide/en"),
    de: () => import("virtual:i18n-partition/ide/de"),
    es: () => import("virtual:i18n-partition/ide/es"),
    zh: () => import("virtual:i18n-partition/ide/zh"),
    pt: () => import("virtual:i18n-partition/ide/pt"),
  },
  settings: {
    en: () => import("virtual:i18n-partition/settings/en"),
    de: () => import("virtual:i18n-partition/settings/de"),
    es: () => import("virtual:i18n-partition/settings/es"),
    zh: () => import("virtual:i18n-partition/settings/zh"),
    pt: () => import("virtual:i18n-partition/settings/pt"),
  },
  extensions: {
    en: () => import("virtual:i18n-partition/extensions/en"),
    de: () => import("virtual:i18n-partition/extensions/de"),
    es: () => import("virtual:i18n-partition/extensions/es"),
    zh: () => import("virtual:i18n-partition/extensions/zh"),
    pt: () => import("virtual:i18n-partition/extensions/pt"),
  },
  workspace: {
    en: () => import("virtual:i18n-partition/workspace/en"),
    de: () => import("virtual:i18n-partition/workspace/de"),
    es: () => import("virtual:i18n-partition/workspace/es"),
    zh: () => import("virtual:i18n-partition/workspace/zh"),
    pt: () => import("virtual:i18n-partition/workspace/pt"),
  },
  misc: {
    en: () => import("virtual:i18n-partition/misc/en"),
    de: () => import("virtual:i18n-partition/misc/de"),
    es: () => import("virtual:i18n-partition/misc/es"),
    zh: () => import("virtual:i18n-partition/misc/zh"),
    pt: () => import("virtual:i18n-partition/misc/pt"),
  },
};

const REQUESTED_PARTITIONS = new Set<DeferredLocalePartition>();
const PARTITION_PROMISES = new Map<string, Promise<void>>();
const LOADED_PARTITION_LANGS = new Set<string>();

function loadDeferredPartitionForLang(
  partition: DeferredLocalePartition,
  lang: UiLanguage,
): Promise<void> {
  const key = `${partition}:${lang}`;
  if (LOADED_PARTITION_LANGS.has(key)) return Promise.resolve();
  const existing = PARTITION_PROMISES.get(key);
  if (existing) return existing;
  const promise = DEFERRED_PARTITION_LOADERS[partition][lang]()
    .then((mod) => {
      const dict = unwrapModule(mod);
      if (Object.keys(dict).length > 0) {
        EXTRA[lang].push(dict);
      }
      LOADED_PARTITION_LANGS.add(key);
      useI18nStore.setState((state) => ({ chunkRevision: state.chunkRevision + 1 }));
    })
    .catch((error: unknown) => {
      PARTITION_PROMISES.delete(key);
      console.warn(`Locale partition "${partition}" (${lang}) could not be loaded`, error);
    });
  PARTITION_PROMISES.set(key, promise);
  return promise;
}

/** Load one deferred partition for `lang` (and English fallback when non-English). */
export function loadDeferredLocalePartition(
  partition: DeferredLocalePartition,
  lang: UiLanguage = useI18nStore.getState().ui,
): Promise<void> {
  REQUESTED_PARTITIONS.add(partition);
  const targets: UiLanguage[] = lang === "en" ? ["en"] : [lang, "en"];
  return Promise.all(targets.map((l) => loadDeferredPartitionForLang(partition, l))).then(
    () => undefined,
  );
}

/**
 * The interface dictionary for `lang` as it is resident right now — English
 * until an on-demand language has finished loading.
 */
export function uiDictionary(lang: UiLanguage): Record<string, unknown> {
  return RESOURCES[lang];
}

/** Load a selected interface dictionary once and refresh mounted translations. */
export function loadUiLocale(lang: UiLanguage): Promise<void> {
  // Also hydrate any previously requested lazy chunks and deferred partitions
  // for the newly active language so switching languages never leaves views stale.
  const hydrateExtras = () => {
    const tasks: Promise<void>[] = [];
    for (const chunk of REQUESTED_CHUNKS) {
      tasks.push(loadLocaleChunkForLang(chunk, lang));
    }
    for (const partition of REQUESTED_PARTITIONS) {
      tasks.push(loadDeferredPartitionForLang(partition, lang));
    }
    return tasks.length > 0 ? Promise.all(tasks).then(() => undefined) : Promise.resolve();
  };

  if (lang === "en") return hydrateExtras();
  if (UI_LOCALE_PROMISES[lang]) return UI_LOCALE_PROMISES[lang];
  const pending = UI_LOCALE_LOADERS[lang]()
    .then((module) => {
      RESOURCES[lang] = unwrapModule(module);
      useI18nStore.setState((state) => ({ chunkRevision: state.chunkRevision + 1 }));
      return hydrateExtras();
    })
    .catch((error: unknown) => {
      delete UI_LOCALE_PROMISES[lang];
      throw error;
    });
  UI_LOCALE_PROMISES[lang] = pending;
  return pending;
}

/**
 * Locale chunks that load on demand.
 *
 * Only the `core` English partition rides in the startup bundle; German,
 * Spanish, Chinese and Portuguese load on demand.
 * A section nobody opens on start — the marketplace's publish studio, say —
 * keeps its strings in `locales/<chunk>/<lang>.json` and asks for them with
 * `useLocaleChunk` when it mounts. Only the active language (+ English fallback
 * when non-English) is fetched, never all five languages at once.
 */
export type LocaleChunk =
  | "access_modes"
  | "chat_tools"
  | "marketplace"
  | "society"
  | "computers"
  | "onboarding"
  | "appshot_editor"
  | "providers"
  | "thread_overview"
  | "pane_review"
  | "custom_cli"
  | "memory"
  | "self_build"
  | "self_improvement"
  | "learning_book"
  | "agent_reviews"
  | "folio"
  | "factory"
  | "trust"
  | "voice"
  | "node_editors";

const VOICE_LOCALES = import.meta.glob("./locales/voice/*.json");

/** Keys that would reach an object's prototype instead of the object. */
const UNSAFE_KEYS = new Set(["__proto__", "constructor", "prototype"]);

function mergeDeep(target: Record<string, unknown>, source: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = { ...target };
  for (const [key, value] of Object.entries(source)) {
    if (UNSAFE_KEYS.has(key)) continue;
    const prev = Object.prototype.hasOwnProperty.call(out, key) ? out[key] : undefined;
    if (
      value &&
      typeof value === "object" &&
      !Array.isArray(value) &&
      prev &&
      typeof prev === "object" &&
      !Array.isArray(prev)
    ) {
      out[key] = mergeDeep(prev as Record<string, unknown>, value as Record<string, unknown>);
    } else if (value && typeof value === "object" && !Array.isArray(value)) {
      out[key] = mergeDeep({}, value as Record<string, unknown>);
    } else {
      out[key] = value;
    }
  }
  return out;
}

/** Every file of one language in a chunk that is split by area (`<area>.<lang>.json`), merged. */
function areaLocale(files: Record<string, () => Promise<unknown>>, lang: UiLanguage): () => Promise<unknown> {
  return () => Promise.all(
    Object.entries(files)
      .filter(([path]) => path.endsWith(`/${lang}.json`) || path.endsWith(`.${lang}.json`))
      .map(([, load]) => load()),
  ).then((mods) => mods.reduce<Record<string, unknown>>((all, mod) => mergeDeep(all, unwrapModule(mod)), {}));
}

function voiceLocale(lang: UiLanguage): () => Promise<unknown> {
  return areaLocale(VOICE_LOCALES, lang);
}

const CHUNK_LOADERS: Record<LocaleChunk, Record<UiLanguage, () => Promise<unknown>>> = {
  chat_tools: {
    en: () => import("./locales/chat_tools/en.json"),
    de: () => import("./locales/chat_tools/de.json"),
    es: () => import("./locales/chat_tools/es.json"),
    zh: () => import("./locales/chat_tools/zh.json"),
    pt: () => import("./locales/chat_tools/pt.json"),
  },
  marketplace: {
    en: () => import("./locales/marketplace/en.json"),
    de: () => import("./locales/marketplace/de.json"),
    es: () => import("./locales/marketplace/es.json"),
    zh: () => import("./locales/marketplace/zh.json"),
    pt: () => import("./locales/marketplace/pt.json"),
  },
  society: {
    en: () => import("./locales/society/en.json"),
    de: () => import("./locales/society/de.json"),
    es: () => import("./locales/society/es.json"),
    zh: () => import("./locales/society/zh.json"),
    pt: () => import("./locales/society/pt.json"),
  },
  computers: {
    en: () => import("./locales/computers/en.json"),
    de: () => import("./locales/computers/de.json"),
    es: () => import("./locales/computers/es.json"),
    zh: () => import("./locales/computers/zh.json"),
    pt: () => import("./locales/computers/pt.json"),
  },
  onboarding: {
    en: () => import("./locales/onboarding/en.json"),
    de: () => import("./locales/onboarding/de.json"),
    es: () => import("./locales/onboarding/es.json"),
    zh: () => import("./locales/onboarding/zh.json"),
    pt: () => import("./locales/onboarding/pt.json"),
  },
  node_editors: {
    en: () => import("./locales/node_editors/en.json"),
    de: () => import("./locales/node_editors/de.json"),
    es: () => import("./locales/node_editors/es.json"),
    zh: () => import("./locales/node_editors/zh.json"),
    pt: () => import("./locales/node_editors/pt.json"),
  },
  appshot_editor: {
    en: () => import("./locales/appshot_editor/en.json"),
    de: () => import("./locales/appshot_editor/de.json"),
    es: () => import("./locales/appshot_editor/es.json"),
    zh: () => import("./locales/appshot_editor/zh.json"),
    pt: () => import("./locales/appshot_editor/pt.json"),
  },
  providers: {
    en: () => import("./locales/providers/en.json"),
    de: () => import("./locales/providers/de.json"),
    es: () => import("./locales/providers/es.json"),
    zh: () => import("./locales/providers/zh.json"),
    pt: () => import("./locales/providers/pt.json"),
  },
  access_modes: {
    en: () => import("./locales/access_modes/en.json"),
    de: () => import("./locales/access_modes/de.json"),
    es: () => import("./locales/access_modes/es.json"),
    zh: () => import("./locales/access_modes/zh.json"),
    pt: () => import("./locales/access_modes/pt.json"),
  },
  custom_cli: {
    en: () => import("./locales/custom_cli/en.json"),
    de: () => import("./locales/custom_cli/de.json"),
    es: () => import("./locales/custom_cli/es.json"),
    zh: () => import("./locales/custom_cli/zh.json"),
    pt: () => import("./locales/custom_cli/pt.json"),
  },
  thread_overview: {
    en: () => import("./locales/thread_overview/en.json"),
    de: () => import("./locales/thread_overview/de.json"),
    es: () => import("./locales/thread_overview/es.json"),
    pt: () => import("./locales/thread_overview/pt.json"),
    zh: () => import("./locales/thread_overview/zh.json"),
  },
  pane_review: {
    en: () => import("./locales/pane_review/en.json"),
    de: () => import("./locales/pane_review/de.json"),
    es: () => import("./locales/pane_review/es.json"),
    zh: () => import("./locales/pane_review/zh.json"),
    pt: () => import("./locales/pane_review/pt.json"),
  },
  memory: {
    en: () => import("./locales/memory/en.json"),
    de: () => import("./locales/memory/de.json"),
    es: () => import("./locales/memory/es.json"),
    zh: () => import("./locales/memory/zh.json"),
    pt: () => import("./locales/memory/pt.json"),
  },
  self_build: {
    en: () => import("./locales/self_build/en.json"),
    de: () => import("./locales/self_build/de.json"),
    es: () => import("./locales/self_build/es.json"),
    zh: () => import("./locales/self_build/zh.json"),
    pt: () => import("./locales/self_build/pt.json"),
  },
  factory: {
    en: () => import("./locales/factory/en.json"),
    de: () => import("./locales/factory/de.json"),
    es: () => import("./locales/factory/es.json"),
    zh: () => import("./locales/factory/zh.json"),
    pt: () => import("./locales/factory/pt.json"),
  },
  self_improvement: {
    en: () => import("./locales/self_improvement/en.json"),
    de: () => import("./locales/self_improvement/de.json"),
    es: () => import("./locales/self_improvement/es.json"),
    zh: () => import("./locales/self_improvement/zh.json"),
    pt: () => import("./locales/self_improvement/pt.json"),
  },
  learning_book: {
    en: () => import("./locales/learning_book/en.json"),
    de: () => import("./locales/learning_book/de.json"),
    es: () => import("./locales/learning_book/es.json"),
    zh: () => import("./locales/learning_book/zh.json"),
    pt: () => import("./locales/learning_book/pt.json"),
  },
  agent_reviews: {
    en: () => import("./locales/agent_reviews/en.json"),
    de: () => import("./locales/agent_reviews/de.json"),
    es: () => import("./locales/agent_reviews/es.json"),
    zh: () => import("./locales/agent_reviews/zh.json"),
    pt: () => import("./locales/agent_reviews/pt.json"),
  },
  folio: {
    en: () => import("./locales/folio/en.json"),
    de: () => import("./locales/folio/de.json"),
    es: () => import("./locales/folio/es.json"),
    zh: () => import("./locales/folio/zh.json"),
    pt: () => import("./locales/folio/pt.json"),
  },
  trust: {
    en: () => import("./locales/trust/en.json"),
    de: () => import("./locales/trust/de.json"),
    es: () => import("./locales/trust/es.json"),
    zh: () => import("./locales/trust/zh.json"),
    pt: () => import("./locales/trust/pt.json"),
  },
  voice: { en: voiceLocale("en"), de: voiceLocale("de"), es: voiceLocale("es"), zh: voiceLocale("zh"), pt: voiceLocale("pt") },
};

const EXTRA: Record<UiLanguage, Record<string, unknown>[]> = { en: [], de: [], es: [], zh: [], pt: [] };
const REQUESTED_CHUNKS = new Set<LocaleChunk>();
const CHUNK_LANG_PROMISES = new Map<string, Promise<void>>();
const LOADED_CHUNK_LANGS = new Set<string>();

function unwrapModule(mod: unknown): Record<string, unknown> {
  const m = mod as { default?: Record<string, unknown> };
  return (m.default ?? (mod as Record<string, unknown>)) as Record<string, unknown>;
}

function loadLocaleChunkForLang(chunk: LocaleChunk, lang: UiLanguage): Promise<void> {
  const key = `${chunk}:${lang}`;
  if (LOADED_CHUNK_LANGS.has(key)) return Promise.resolve();
  const existing = CHUNK_LANG_PROMISES.get(key);
  if (existing) return existing;
  const promise = CHUNK_LOADERS[chunk][lang]()
    .then((mod) => {
      EXTRA[lang].push(unwrapModule(mod));
      LOADED_CHUNK_LANGS.add(key);
      // Bump the revision so every `useT` consumer re-renders with the strings.
      useI18nStore.setState((state) => ({ chunkRevision: state.chunkRevision + 1 }));
    })
    .catch((error: unknown) => {
      CHUNK_LANG_PROMISES.delete(key);
      throw error;
    });
  CHUNK_LANG_PROMISES.set(key, promise);
  return promise;
}

/**
 * Load one chunk for the active UI language (+ English fallback if non-English).
 * Idempotent and shared across callers; never downloads unused languages.
 */
export function loadLocaleChunk(
  chunk: LocaleChunk,
  lang: UiLanguage = useI18nStore.getState().ui,
): Promise<void> {
  REQUESTED_CHUNKS.add(chunk);
  const targets: UiLanguage[] = lang === "en" ? ["en"] : [lang, "en"];
  return Promise.all(targets.map((l) => loadLocaleChunkForLang(chunk, l))).then(
    () => undefined,
  );
}

/** True once `chunk` is resident for the active language — for tests and imperative callers. */
export function isLocaleChunkLoaded(
  chunk: LocaleChunk,
  lang: UiLanguage = useI18nStore.getState().ui,
): boolean {
  return LOADED_CHUNK_LANGS.has(`${chunk}:${lang}`) && LOADED_CHUNK_LANGS.has(`${chunk}:en`);
}

/**
 * Mount-time loader for a view that needs a chunk. Returns `true` once the
 * strings are resident for the active language; the view decides whether to wait on it.
 */
export function useLocaleChunk(chunk: LocaleChunk): boolean {
  const lang = useI18nStore((s) => s.ui);
  const revision = useI18nStore((s) => s.chunkRevision);
  useEffect(() => {
    void loadLocaleChunk(chunk, lang).catch((error: unknown) => {
      console.warn(`Locale chunk "${chunk}" could not be loaded`, error);
    });
  }, [chunk, lang]);
  // `revision` is read so the hook re-evaluates when any chunk lands.
  void revision;
  return isLocaleChunkLoaded(chunk, lang);
}

const UI_KEY = "jarvis.ui.language";
const REPLY_KEY = "jarvis.reply.language";
const SUBTITLE_KEY = "jarvis.subtitle.language";
const STT_KEY = "jarvis.stt.language";

// Monotonic epochs incremented on every local write so a slow, in-flight
// hydrate GET can never overwrite a newer user click.
let uiWriteEpoch = 0;
let replyWriteEpoch = 0;
let subtitleWriteEpoch = 0;
let sttWriteEpoch = 0;

function readUi(): UiLanguage {
  try {
    const norm = normalizeUiLanguage(localStorage.getItem(UI_KEY));
    if (norm) return norm;
  } catch {
    /* SSR / private mode */
  }
  return "en";
}

function readReply(): ReplyLanguage {
  try {
    const norm = normalizeReplyLanguage(localStorage.getItem(REPLY_KEY));
    if (norm) return norm;
  } catch {
    /* ignore */
  }
  return "auto";
}

function readSubtitle(): SubtitleLanguage {
  try {
    const norm = normalizeSubtitleLanguage(localStorage.getItem(SUBTITLE_KEY));
    if (norm) return norm;
  } catch {
    /* ignore */
  }
  return "same";
}

function readStt(): SttLanguage {
  try {
    const raw = localStorage.getItem(STT_KEY);
    if (isSttLanguage(raw)) return raw;
  } catch {
    /* ignore */
  }
  return "auto";
}

function pushReply(lang: ReplyLanguage): void {
  try {
    void fetch(REPLY_LANGUAGE_ENDPOINT, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ language: lang }),
    }).catch(() => {
      /* offline / headless — localStorage re-syncs on next mount */
    });
  } catch {
    /* fetch unavailable (SSR / tests without stub) */
  }
}

export async function hydrateReplyLanguage(): Promise<void> {
  const epoch = replyWriteEpoch;
  try {
    const res = await fetch(REPLY_LANGUAGE_ENDPOINT);
    if (!res.ok || epoch !== replyWriteEpoch) return;
    const body = (await res.json()) as { language?: unknown };
    if (epoch !== replyWriteEpoch) return;
    const norm = normalizeReplyLanguage(body.language);
    if (norm) {
      useI18nStore.getState().setReply(norm, { push: false });
    }
  } catch {
    /* keep the local value */
  }
}

function pushSubtitle(lang: SubtitleLanguage): void {
  try {
    void fetch(SUBTITLE_LANGUAGE_ENDPOINT, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ language: lang }),
    }).catch(() => {
      /* offline / headless — localStorage re-syncs on next mount */
    });
  } catch {
    /* fetch unavailable (SSR / tests without stub) */
  }
}

export async function hydrateSubtitleLanguage(): Promise<void> {
  const epoch = subtitleWriteEpoch;
  try {
    const res = await fetch(SUBTITLE_LANGUAGE_ENDPOINT);
    if (!res.ok || epoch !== subtitleWriteEpoch) return;
    const body = (await res.json()) as { language?: unknown };
    if (epoch !== subtitleWriteEpoch) return;
    const norm = normalizeSubtitleLanguage(body.language);
    if (norm) {
      useI18nStore.getState().setSubtitle(norm, { push: false });
    }
  } catch {
    /* keep the local value */
  }
}

function pushStt(lang: SttLanguage): void {
  try {
    void fetch(STT_LANGUAGE_ENDPOINT, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ language: lang }),
    }).catch(() => {
      /* offline / headless — localStorage re-syncs on next mount */
    });
  } catch {
    /* fetch unavailable (SSR / tests without stub) */
  }
}

export async function hydrateSttLanguage(): Promise<void> {
  const epoch = sttWriteEpoch;
  try {
    const res = await fetch(STT_LANGUAGE_ENDPOINT);
    if (!res.ok) return;
    const body = (await res.json()) as { language?: unknown; options?: unknown };
    if (Array.isArray(body.options)) {
      const options = body.options.filter(isSttLanguage);
      if (options.length) useI18nStore.getState().setSttOptions(options);
    }
    if (epoch !== sttWriteEpoch) return;
    if (isSttLanguage(body.language)) {
      useI18nStore.getState().setStt(body.language, { push: false });
    }
  } catch {
    /* keep the local value */
  }
}

function pushUi(lang: UiLanguage): void {
  try {
    void fetch(UI_LANGUAGE_ENDPOINT, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ language: lang }),
    }).catch(() => {
      /* offline / headless — localStorage re-syncs on next mount */
    });
  } catch {
    /* fetch unavailable (SSR / tests without stub) */
  }
}

export async function hydrateUiLanguage(): Promise<void> {
  const epoch = uiWriteEpoch;
  try {
    const res = await fetch(UI_LANGUAGE_ENDPOINT);
    if (!res.ok || epoch !== uiWriteEpoch) return;
    const body = (await res.json()) as { language?: unknown };
    if (epoch !== uiWriteEpoch) return;
    const norm = normalizeUiLanguage(body.language);
    if (norm) {
      useI18nStore.getState().setUi(norm, { push: false });
    }
  } catch {
    /* keep the local value */
  }
}

function applyDocumentLanguage(lang: UiLanguage): void {
  try {
    document.documentElement.lang = lang === "zh" ? "zh-CN" : lang === "pt" ? "pt-PT" : lang;
  } catch {
    /* SSR / tests without a document */
  }
}

interface I18nState {
  ui: UiLanguage;
  reply: ReplyLanguage;
  subtitle: SubtitleLanguage;
  stt: SttLanguage;
  /** Languages the recogniser accepts, as reported by the backend. */
  sttOptions: readonly string[];
  /** Bumped each time a lazy locale chunk lands, so `useT` consumers re-render. */
  chunkRevision: number;
  setUi: (lang: UiLanguage, opts?: { push?: boolean }) => void;
  setReply: (lang: ReplyLanguage, opts?: { push?: boolean }) => void;
  setSubtitle: (lang: SubtitleLanguage, opts?: { push?: boolean }) => void;
  setStt: (lang: SttLanguage, opts?: { push?: boolean }) => void;
  setSttOptions: (options: readonly string[]) => void;
}

export const useI18nStore = create<I18nState>((set) => ({
  ui: readUi(),
  reply: readReply(),
  subtitle: readSubtitle(),
  stt: readStt(),
  sttOptions: STT_FALLBACK_OPTIONS,
  chunkRevision: 0,
  setSttOptions: (options) => set({ sttOptions: options }),
  setUi: (lang, opts) => {
    if (opts?.push !== false) {
      uiWriteEpoch += 1;
    }
    try {
      localStorage.setItem(UI_KEY, lang);
    } catch {
      /* ignore */
    }
    set({ ui: lang });
    applyDocumentLanguage(lang);
    void loadUiLocale(lang).catch((error: unknown) => {
      console.warn("Interface language could not be loaded", error);
    });
    if (opts?.push !== false) {
      pushUi(lang);
    }
  },
  setReply: (lang, opts) => {
    if (opts?.push !== false) {
      replyWriteEpoch += 1;
    }
    try {
      localStorage.setItem(REPLY_KEY, lang);
    } catch {
      /* ignore */
    }
    set({ reply: lang });
    if (opts?.push !== false) {
      pushReply(lang);
    }
  },
  setSubtitle: (lang, opts) => {
    if (opts?.push !== false) {
      subtitleWriteEpoch += 1;
    }
    try {
      localStorage.setItem(SUBTITLE_KEY, lang);
    } catch {
      /* ignore */
    }
    set({ subtitle: lang });
    if (opts?.push !== false) {
      pushSubtitle(lang);
    }
  },
  setStt: (lang, opts) => {
    if (opts?.push !== false) {
      sttWriteEpoch += 1;
    }
    try {
      localStorage.setItem(STT_KEY, lang);
    } catch {
      /* ignore */
    }
    set({ stt: lang });
    if (opts?.push !== false) {
      pushStt(lang);
    }
  },
}));

/**
 * Resolve a key from the active language, then English, then the key itself.
 * If the key lives in a deferred partition that has not loaded yet, trigger
 * its on-demand load for the active language (+ English fallback) so all
 * `useT` consumers re-render automatically when the chunk arrives.
 */
function resolve(lang: UiLanguage, key: string): string {
  const parts = key.split(".");
  const tryLookup = (root: Record<string, unknown>): string | null => {
    let cur: unknown = root;
    for (const p of parts) {
      if (cur && typeof cur === "object" && Object.prototype.hasOwnProperty.call(cur, p)) {
        cur = (cur as Record<string, unknown>)[p];
      } else {
        return null;
      }
    }
    return typeof cur === "string" ? cur : null;
  };
  const tryChunks = (l: UiLanguage): string | null => {
    for (const extra of EXTRA[l]) {
      const hit = tryLookup(extra);
      if (hit !== null) return hit;
    }
    return null;
  };
  const hit =
    tryLookup(RESOURCES[lang]) ??
    tryChunks(lang) ??
    tryLookup(RESOURCES.en) ??
    tryChunks("en");
  if (hit !== null) return hit;

  const partition = classifyLocaleNamespace(parts[0] ?? "");
  if (partition !== "core") {
    void loadDeferredLocalePartition(partition, lang);
  }
  return key;
}

const NAME_TOKEN = /\{name\}/g;

export function interpolateName(text: string, name: string): string {
  if (!name || !text.includes("{name}")) return text;
  return text.replace(NAME_TOKEN, () => name);
}

export function translate(key: string): string {
  const lang = useI18nStore.getState().ui;
  const name = useEventStore.getState().assistantName;
  return interpolateName(resolve(lang, key), name);
}

export function fill(template: string, vars: Record<string, string | number>): string {
  return template.replace(/\{(\w+)\}/g, (match, key: string) =>
    Object.prototype.hasOwnProperty.call(vars, key) && vars[key] !== undefined
      ? String(vars[key])
      : match,
  );
}

const initialUi = useI18nStore.getState().ui;
applyDocumentLanguage(initialUi);
if (initialUi !== "en") {
  void loadUiLocale(initialUi).catch(() => undefined);
}

export function useT(): (key: string) => string {
  const lang = useI18nStore((s) => s.ui);
  // Re-render when a lazy locale chunk or deferred partition lands.
  const chunkRevision = useI18nStore((s) => s.chunkRevision);
  const assistantName = useEventStore((s) => s.assistantName);
  return useCallback(
    (key: string) => {
      void chunkRevision;
      return interpolateName(resolve(lang, key), assistantName);
    },
    [lang, chunkRevision, assistantName],
  );
}

export function useUiLanguage(): UiLanguage {
  return useI18nStore((s) => s.ui);
}

export function useReplyLanguage(): ReplyLanguage {
  return useI18nStore((s) => s.reply);
}

export function useSubtitleLanguage(): SubtitleLanguage {
  return useI18nStore((s) => s.subtitle);
}

export function useSttLanguage(): SttLanguage {
  return useI18nStore((s) => s.stt);
}

export function useSttLanguageOptions(): readonly string[] {
  return useI18nStore((s) => s.sttOptions);
}

export function setUiLanguage(lang: UiLanguage): void {
  useI18nStore.getState().setUi(lang);
}

export function setReplyLanguage(lang: ReplyLanguage): void {
  useI18nStore.getState().setReply(lang);
}

export function setSubtitleLanguage(lang: SubtitleLanguage): void {
  useI18nStore.getState().setSubtitle(lang);
}

export function setSttLanguage(lang: SttLanguage): void {
  useI18nStore.getState().setStt(lang);
}
