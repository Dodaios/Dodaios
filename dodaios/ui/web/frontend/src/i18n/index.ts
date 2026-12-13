/**
 * In-house i18n for the desktop app.
 *
 * The small Zustand implementation avoids a framework dependency. English is
 * part of the first render; the other interface languages load on demand so
 * their full dictionaries do not delay the default startup path.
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
import enJson from "./locales/en.json";
import { useEventStore } from "@/store/events";

export type UiLanguage = "en" | "de" | "es" | "zh" | "pt";
// "auto" mirrors the user's input language; the rest hard-pin the reply language.
// Mirrors jarvis/brain/manager.py::SUPPORTED_REPLY_LANGUAGES (single source of truth).
export type ReplyLanguage = "auto" | "en" | "de" | "es" | "pt";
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
const UI_LANGUAGE_ENDPOINT = "/api/settings/ui-language";
const STT_LANGUAGE_ENDPOINT = "/api/settings/stt-language";
const REPLY_VALUES: readonly ReplyLanguage[] = ["auto", "en", "de", "es", "pt"];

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

// A shape check, not a membership check: the authoritative set lives on the
// backend and is fetched, so anything that looks like a language code is kept.
const STT_CODE_RE = /^[a-z]{2,3}(-[a-z0-9]{2,8})*$/i;

function isSttLanguage(v: unknown): v is SttLanguage {
  return typeof v === "string" && (v === "auto" || STT_CODE_RE.test(v));
}

const RESOURCES: Record<UiLanguage, Record<string, unknown>> = {
  en: enJson as Record<string, unknown>,
  de: enJson as Record<string, unknown>,
  es: enJson as Record<string, unknown>,
  zh: enJson as Record<string, unknown>,
  pt: enJson as Record<string, unknown>,
};

type LazyUiLanguage = Exclude<UiLanguage, "en">;

const UI_LOCALE_LOADERS: Record<LazyUiLanguage, () => Promise<unknown>> = {
  de: () => import("./locales/de.json"),
  es: () => import("./locales/es.json"),
  zh: () => import("./locales/zh.json"),
  pt: () => import("./locales/pt.json"),
};
const UI_LOCALE_PROMISES: Partial<Record<LazyUiLanguage, Promise<void>>> = {};

/**
 * The interface dictionary for `lang` as it is resident right now — English
 * until an on-demand language has finished loading.
 */
export function uiDictionary(lang: UiLanguage): Record<string, unknown> {
  return RESOURCES[lang];
}

/** Load a selected interface dictionary once and refresh mounted translations. */
export function loadUiLocale(lang: UiLanguage): Promise<void> {
  if (lang === "en") return Promise.resolve();
  if (UI_LOCALE_PROMISES[lang]) return UI_LOCALE_PROMISES[lang];
  const pending = UI_LOCALE_LOADERS[lang]().then((module) => {
    RESOURCES[lang] = unwrapModule(module);
    useI18nStore.setState((state) => ({ chunkRevision: state.chunkRevision + 1 }));
  }).catch((error: unknown) => {
    delete UI_LOCALE_PROMISES[lang];
    throw error;
  });
  UI_LOCALE_PROMISES[lang] = pending;
  return pending;
}

/**
 * Locale chunks that load on demand.
 *
 * English rides in the startup bundle; German, Spanish, Chinese and Portuguese
 * load on demand.
 * A section nobody opens on start — the marketplace's publish studio, say —
 * keeps its strings in
 * `locales/<chunk>/<lang>.json` and asks for them with `useLocaleChunk` when
 * it mounts. Until the chunk has arrived, `t()` returns the key, so a view
 * that cares waits for `ready` before it paints.
 */
export type LocaleChunk =
  | "chat_tools"
  | "marketplace"
  | "local_models"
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
  local_models: {
    en: () => import("./locales/local_models/en.json"),
    de: () => import("./locales/local_models/de.json"),
    es: () => import("./locales/local_models/es.json"),
    zh: () => import("./locales/local_models/zh.json"),
    pt: () => import("./locales/local_models/pt.json"),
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
  // First-run guide and app tour: read on one boot, then only on a replay.
  onboarding: {
    en: () => import("./locales/onboarding/en.json"),
    de: () => import("./locales/onboarding/de.json"),
    es: () => import("./locales/onboarding/es.json"),
    zh: () => import("./locales/onboarding/zh.json"),
    pt: () => import("./locales/onboarding/pt.json"),
  },
  // The node editors (a sheet, deck, document, page, dashboard or clip in Edit):
  // several hundred strings that only an open editor reads.
  node_editors: {
    en: () => import("./locales/node_editors/en.json"),
    de: () => import("./locales/node_editors/de.json"),
    es: () => import("./locales/node_editors/es.json"),
    zh: () => import("./locales/node_editors/zh.json"),
    pt: () => import("./locales/node_editors/pt.json"),
  },
  // The appshot editor: opened from a capture, never on start.
  appshot_editor: {
    en: () => import("./locales/appshot_editor/en.json"),
    de: () => import("./locales/appshot_editor/de.json"),
    es: () => import("./locales/appshot_editor/es.json"),
    zh: () => import("./locales/appshot_editor/zh.json"),
    pt: () => import("./locales/appshot_editor/pt.json"),
  },
  // The provider page (Settings → API Keys).
  providers: {
    en: () => import("./locales/providers/en.json"),
    de: () => import("./locales/providers/de.json"),
    es: () => import("./locales/providers/es.json"),
    zh: () => import("./locales/providers/zh.json"),
    pt: () => import("./locales/providers/pt.json"),
  },
  // A pane's "Review changes" dialog: opened from its title bar, never on start.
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
  // The Memory section (the vault reader, map and editor).
  memory: {
    en: () => import("./locales/memory/en.json"),
    de: () => import("./locales/memory/de.json"),
    es: () => import("./locales/memory/es.json"),
    zh: () => import("./locales/memory/zh.json"),
    pt: () => import("./locales/memory/pt.json"),
  },
  // "Built for you": what the self-building loop made, opened from its nav row.
  self_build: {
    en: () => import("./locales/self_build/en.json"),
    de: () => import("./locales/self_build/de.json"),
    es: () => import("./locales/self_build/es.json"),
    zh: () => import("./locales/self_build/zh.json"),
    pt: () => import("./locales/self_build/pt.json"),
  },
  // Factory: the walkable works. Its signs, consoles and handheld are all in this chunk.
  factory: {
    en: () => import("./locales/factory/en.json"),
    de: () => import("./locales/factory/de.json"),
    es: () => import("./locales/factory/es.json"),
    zh: () => import("./locales/factory/zh.json"),
    pt: () => import("./locales/factory/pt.json"),
  },
  // Self-improvement: what the assistant measured and changed in itself, opened from its nav row.
  self_improvement: {
    en: () => import("./locales/self_improvement/en.json"),
    de: () => import("./locales/self_improvement/de.json"),
    es: () => import("./locales/self_improvement/es.json"),
    zh: () => import("./locales/self_improvement/zh.json"),
    pt: () => import("./locales/self_improvement/pt.json"),
  },
  // The learning book: one page over the four learning loops, opened from its nav row.
  learning_book: {
    en: () => import("./locales/learning_book/en.json"),
    de: () => import("./locales/learning_book/de.json"),
    es: () => import("./locales/learning_book/es.json"),
    zh: () => import("./locales/learning_book/zh.json"),
    pt: () => import("./locales/learning_book/pt.json"),
  },
  // Folio: the proposals, runs and reviews of the build loop, opened from its rail icon.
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
  // Settings → Trust and privacy: the rules page and the "what it knows" overview.
  // The nav label and the undo toast ride in the startup bundle (`trust.*` in
  // the main files); everything else waits for this chunk.
  trust: {
    en: () => import("./locales/trust/en.json"),
    de: () => import("./locales/trust/de.json"),
    es: () => import("./locales/trust/es.json"),
    zh: () => import("./locales/trust/zh.json"),
    pt: () => import("./locales/trust/pt.json"),
  },
  // The Voice section. One file per tab and language (`voice/<tab>.<lang>.json`),
  // every key under the `voiceui` root.
  voice: { en: voiceLocale("en"), de: voiceLocale("de"), es: voiceLocale("es"), zh: voiceLocale("zh"), pt: voiceLocale("pt") },
};

const EXTRA: Record<UiLanguage, Record<string, unknown>[]> = { en: [], de: [], es: [], zh: [], pt: [] };
const CHUNK_PROMISES: Partial<Record<LocaleChunk, Promise<void>>> = {};

function unwrapModule(mod: unknown): Record<string, unknown> {
  const m = mod as { default?: Record<string, unknown> };
  return (m.default ?? (mod as Record<string, unknown>)) as Record<string, unknown>;
}

/** Load one chunk for every language; idempotent, shared across callers. */
export function loadLocaleChunk(chunk: LocaleChunk): Promise<void> {
  const pending = CHUNK_PROMISES[chunk];
  if (pending) return pending;
  const loaders = CHUNK_LOADERS[chunk];
  const langs = Object.keys(loaders) as UiLanguage[];
  const promise = Promise.all(
    langs.map(async (lang) => [lang, unwrapModule(await loaders[lang]())] as const),
  )
    .then((entries) => {
      for (const [lang, dict] of entries) {
        EXTRA[lang].push(dict);
      }
      LOADED_CHUNKS.add(chunk);
      // Bump the revision so every `useT` consumer re-renders with the strings.
      useI18nStore.setState((state) => ({ chunkRevision: state.chunkRevision + 1 }));
    })
    .catch((error: unknown) => {
      delete CHUNK_PROMISES[chunk];
      throw error;
    });
  CHUNK_PROMISES[chunk] = promise;
  return promise;
}

/** True once `chunk` is resident — for tests and imperative callers. */
export function isLocaleChunkLoaded(chunk: LocaleChunk): boolean {
  return LOADED_CHUNKS.has(chunk);
}
const LOADED_CHUNKS = new Set<LocaleChunk>();

/**
 * Mount-time loader for a view that needs a chunk. Returns `true` once the
 * strings are resident; the view decides whether to wait on it.
 */
export function useLocaleChunk(chunk: LocaleChunk): boolean {
  const revision = useI18nStore((s) => s.chunkRevision);
  useEffect(() => {
    void loadLocaleChunk(chunk).catch((error: unknown) => {
      console.warn(`Locale chunk "${chunk}" could not be loaded`, error);
    });
  }, [chunk]);
  // `revision` is read so the hook re-evaluates when any chunk lands.
  void revision;
  return LOADED_CHUNKS.has(chunk);
}

const UI_KEY = "jarvis.ui.language";
const REPLY_KEY = "jarvis.reply.language";
const STT_KEY = "jarvis.stt.language";

// Monotonic epochs incremented on every local write so a slow, in-flight
// hydrate GET can never overwrite a newer user click.
let uiWriteEpoch = 0;
let replyWriteEpoch = 0;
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

function readStt(): SttLanguage {
  try {
    const raw = localStorage.getItem(STT_KEY);
    if (isSttLanguage(raw)) return raw;
  } catch {
    /* ignore */
  }
  return "auto";
}

/**
 * Push the reply language to the backend BrainManager. Fire-and-forget: the UI
 * stays responsive and a transient backend hiccup never blocks the click. The
 * backend is the runtime source of truth — without this call the choice would
 * die in localStorage (the original bug).
 */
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

/**
 * Pull the persisted reply language from the backend and reflect it in the
 * store, so the UI shows the real boot default after a restart. Call once on
 * app mount. On failure the localStorage value (already in the store) stands.
 */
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

/**
 * Push the STT recognition language to the backend. Fire-and-forget. Persists to
 * jarvis.toml [stt].language; applies on the next voice restart (the STT provider
 * is built once at voice bootstrap), so the UI hints at a restart after a change.
 */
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

/**
 * Pull the persisted STT recognition language AND the list of languages the
 * recogniser accepts from the backend, and reflect both so the UI shows the real
 * boot default. Call once on the Languages view mount. On failure the
 * localStorage value (already in the store) stands.
 *
 * The option list is fetched rather than hardcoded: it is every language the
 * recogniser understands, and a copy kept here would drift from the backend's
 * (AP-4) the first time one is added.
 */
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

/**
 * Push the interface (display) language to the backend. The UI language is now
 * backend-backed (not just localStorage) so a voice command / the Control API
 * can change it and every open client switches live. Fire-and-forget.
 */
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

/**
 * Pull the persisted interface language from the backend and reflect it (so a
 * voice/Control-API change made while the app was closed, or on another client,
 * shows up). Called on mount and when a ConfigReloaded for ui.language arrives.
 */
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

/**
 * Mirror the interface language onto `<html lang>`. Chinese text falls back to
 * a system font, and the tag is what makes the browser pick Simplified Chinese
 * glyphs instead of another CJK locale's forms. Portuguese is European
 * Portuguese, so it is tagged `pt-PT` rather than the bare `pt`.
 */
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
  stt: SttLanguage;
  /** Languages the recogniser accepts, as reported by the backend. */
  sttOptions: readonly string[];
  /** Bumped each time a lazy locale chunk lands, so `useT` consumers re-render. */
  chunkRevision: number;
  setUi: (lang: UiLanguage, opts?: { push?: boolean }) => void;
  setReply: (lang: ReplyLanguage, opts?: { push?: boolean }) => void;
  setStt: (lang: SttLanguage, opts?: { push?: boolean }) => void;
  setSttOptions: (options: readonly string[]) => void;
}

export const useI18nStore = create<I18nState>((set) => ({
  ui: readUi(),
  reply: readReply(),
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
    // Default: propagate to the backend (the new source of truth). The WS
    // handler and hydrate pass push:false to avoid a GET/PUT echo loop.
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
    // Default: propagate to the backend. Hydrate passes push:false to avoid a
    // GET→PUT echo loop.
    if (opts?.push !== false) {
      pushReply(lang);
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
    // Default: propagate to the backend. Hydrate passes push:false to avoid a
    // GET→PUT echo loop.
    if (opts?.push !== false) {
      pushStt(lang);
    }
  },
}));

/**
 * Resolve a key from the active language, then English, then the key itself.
 * A failed optional dictionary load never renders an undefined label.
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
  return (
    tryLookup(RESOURCES[lang]) ??
    tryChunks(lang) ??
    tryLookup(RESOURCES.en) ??
    tryChunks("en") ??
    key
  );
}

// The assistant-name token. Any locale value referring to the assistant by name
// uses `{name}` instead of a hardcoded "Jarvis", so a rename (the configurable
// assistant identity) propagates to EVERY translated string — headings, profile
// copy, onboarding, etc. — through one substitution. Non-collision verified:
// no other locale value contains a literal "{name}" (numeric placeholders use
// the `{0}` form). The substitution is a no-op for strings without the token.
const NAME_TOKEN = /\{name\}/g;

export function interpolateName(text: string, name: string): string {
  if (!name || !text.includes("{name}")) return text;
  // Function replacer avoids String.prototype.replace interpreting `$&`, `$1`, `$$`
  // inside a user-chosen assistant name.
  return text.replace(NAME_TOKEN, () => name);
}

/**
 * Imperative, non-hook translate accessor.
 *
 * `useT` is a React hook and is illegal outside a component body (class
 * components, module-level helpers). This reads the current UI language from
 * the store directly — the same pattern the codebase already uses via
 * `useEventStore.getState()`. It interpolates the assistant name too, so the
 * `{name}` token works the same as in `useT`.
 */
export function translate(key: string): string {
  const lang = useI18nStore.getState().ui;
  const name = useEventStore.getState().assistantName;
  return interpolateName(resolve(lang, key), name);
}

/**
 * Fill `{token}` placeholders in a translated string.
 *
 * The resolver interpolates exactly one token — the assistant's name — and
 * takes no variables, so counts, names and titles are substituted by the view
 * with this helper rather than by widening a resolver every locale and every
 * view depend on. Unknown tokens are left in place, visibly, so a typo in a
 * locale file reads as a bug rather than vanishing.
 */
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
  // Re-render when a lazy locale chunk lands, so keys turn into strings.
  const chunkRevision = useI18nStore((s) => s.chunkRevision);
  // Reactive: every t() consumer re-renders when the assistant name changes,
  // so a Settings rename live-updates the whole UI. Selector-scoped, so other
  // store mutations (voiceState, transcript, …) do NOT trigger a re-render.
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

export function useSttLanguage(): SttLanguage {
  return useI18nStore((s) => s.stt);
}

/** Languages the recogniser accepts (from the backend; "auto" until it loads). */
export function useSttLanguageOptions(): readonly string[] {
  return useI18nStore((s) => s.sttOptions);
}

export function setUiLanguage(lang: UiLanguage): void {
  useI18nStore.getState().setUi(lang);
}

export function setReplyLanguage(lang: ReplyLanguage): void {
  useI18nStore.getState().setReply(lang);
}

export function setSttLanguage(lang: SttLanguage): void {
  useI18nStore.getState().setStt(lang);
}
