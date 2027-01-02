/**
 * One number/locale policy for the whole Run Inspector.
 *
 * Bare `toLocaleString()` follows the BROWSER's locale, not the app's UI
 * language. On a German-locale machine running the English UI that rendered
 * "3.613" for 3613 tokens — which an English reader parses as three-point-six.
 * Worse, the same run showed the value three different ways (raw "3613", German
 * "3.613", and a locale-aware "3,613") depending on which panel drew it.
 * Everything here routes through the UI language instead.
 */
import { useUiLanguage } from "@/i18n";

export function localeForUiLanguage(language: string): string {
  const primary = String(language || "").trim().toLowerCase().replace(/_/g, "-").split("-", 1)[0];
  if (primary === "de") return "de-DE";
  if (primary === "es") return "es-ES";
  if (primary === "zh") return "zh-CN";
  if (primary === "pt") return "pt-PT";
  return "en-US";
}

/** The BCP-47 locale matching the app's current UI language. */
export function useRunLocale(): string {
  return localeForUiLanguage(useUiLanguage());
}

/** Thousands-grouped integer in the UI language. */
export function fmtInt(n: number, locale: string): string {
  return n.toLocaleString(locale);
}

/** Compact duration: sub-second in ms, otherwise seconds with one decimal. */
export function fmtMs(ms: number): string {
  if (ms <= 0) return "0ms";
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`;
  return `${Math.round(ms)}ms`;
}

const CLOCKS = new Map<string, Intl.DateTimeFormat>();

/** Hour and minute in the UI language; the formatter is kept because every timeline step asks. */
export function fmtClock(ms: number, locale: string): string {
  let format = CLOCKS.get(locale);
  if (!format) {
    format = new Intl.DateTimeFormat(locale, { hour: "2-digit", minute: "2-digit" });
    CLOCKS.set(locale, format);
  }
  return format.format(ms);
}
