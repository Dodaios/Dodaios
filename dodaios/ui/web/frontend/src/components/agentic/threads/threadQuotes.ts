import { create } from "zustand";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";

/**
 * Text passages quoted from a thread's conversation or reasoning trace, held
 * as compact chips in a composer until the next message is sent.
 *
 * A store (rather than local composer state) lets a selection in any thread
 * column attach a quote to its own composer, or open the IDE side panel's
 * Chat tab (`SIDE_CHAT_QUOTE_KEY`) with the quote already staged before that
 * tab has even mounted.
 */

export interface ComposerQuote {
  id: string;
  /** Exact selected passage with outer blank lines stripped and inner layout intact. */
  text: string;
}

/** Shared target key for the Agentic IDE side panel's Chat tab. */
export const SIDE_CHAT_QUOTE_KEY = "side-chat";

/** Target key for a team thread's composer. */
export const teamQuoteKey = (teamId: string) => `team:${teamId}`;

/** Stable empty array for Zustand selectors when a composer holds no quotes. */
export const NO_QUOTES: readonly ComposerQuote[] = [];

/** Word and character caps for a quote chip's single-line preview. */
export const QUOTE_PREVIEW_MAX_WORDS = 12;
export const QUOTE_PREVIEW_MAX_CHARS = 84;

let nextId = 1;

function newQuoteId(): string {
  return `q-${Date.now().toString(36)}-${(nextId++).toString(36)}`;
}

/**
 * Clean outer blank lines from a browser text selection while preserving
 * multi-line code indentation inside the passage.
 */
export function normalizeQuoteText(raw: string): string {
  const lines = raw.replace(/\r\n?/g, "\n").split("\n");
  while (lines.length > 0 && lines[0].trim() === "") lines.shift();
  while (lines.length > 0 && lines[lines.length - 1].trim() === "") lines.pop();
  if (lines.length === 0) return "";
  if (lines.length === 1) return lines[0].trim();
  return lines.map((line) => line.replace(/[ \t]+$/, "")).join("\n");
}

export interface QuotePreview {
  /** Compact single-line snippet shown inside the composer chip. */
  preview: string;
  /** True when the preview cut words or characters off the passage. */
  truncated: boolean;
  /** True when expanding the chip reveals more text or original line breaks. */
  expandable: boolean;
  lineCount: number;
  wordCount: number;
}

/** Clip `flat` to `maxChars`, preferring a word boundary when one sits nearby. */
function clipChars(flat: string, maxChars: number): string {
  if (flat.length <= maxChars) return flat;
  const slice = flat.slice(0, maxChars).trimEnd();
  const lastSpace = slice.lastIndexOf(" ");
  if (lastSpace >= Math.floor(maxChars * 0.6)) return slice.slice(0, lastSpace).trimEnd();
  return slice;
}

/** Build the compact one-line preview shown in a composer quote chip. */
export function quotePreview(
  text: string,
  maxWords = QUOTE_PREVIEW_MAX_WORDS,
  maxChars = QUOTE_PREVIEW_MAX_CHARS,
): QuotePreview {
  const normalized = normalizeQuoteText(text);
  const lineCount = normalized ? normalized.split("\n").length : 0;
  const flat = normalized.replace(/\s+/g, " ").trim();
  if (!flat) return { preview: "", truncated: false, expandable: false, lineCount: 0, wordCount: 0 };
  const words = flat.split(" ");
  const wordCount = words.length;
  if (wordCount > maxWords) {
    const snippet = clipChars(words.slice(0, maxWords).join(" "), maxChars);
    return { preview: `${snippet}…`, truncated: true, expandable: true, lineCount, wordCount };
  }
  if (flat.length > maxChars) {
    return { preview: `${clipChars(flat, maxChars)}…`, truncated: true, expandable: true, lineCount, wordCount };
  }
  return { preview: flat, truncated: false, expandable: lineCount > 1, lineCount, wordCount };
}

/** Prefix every line of a passage as a standard Markdown blockquote. */
function toBlockquote(text: string): string {
  return text
    .replace(/\r\n?/g, "\n")
    .split("\n")
    .map((line) => (line.length > 0 ? `> ${line}` : ">"))
    .join("\n");
}

/** Combine attached quotes with the typed message into the outgoing prompt. */
export function formatQuotedMessage(quotes: readonly ComposerQuote[], text: string): string {
  const body = text.trim();
  if (quotes.length === 0) return body;
  const quoted = quotes.map((quote) => toBlockquote(quote.text)).join("\n\n");
  return body ? `${quoted}\n\n${body}` : quoted;
}

/**
 * Split leading Markdown blockquote blocks from a sent user message so the
 * bubble can draw quoted passages quietly above the typed reply.
 */
export function splitLeadingQuotes(text: string): { quotes: string[]; body: string } {
  const normalized = text.replace(/\r\n?/g, "\n");
  if (!/^>(?:[ \t]|$)/.test(normalized)) return { quotes: [], body: text };
  const lines = normalized.split("\n");
  const quotes: string[] = [];
  let current: string[] = [];
  let index = 0;

  while (index < lines.length) {
    const line = lines[index];
    if (/^>(?:[ \t]|$)/.test(line)) {
      current.push(line.replace(/^>[ \t]?/, ""));
      index += 1;
      continue;
    }
    if (line.trim() === "") {
      if (current.length > 0) {
        quotes.push(current.join("\n"));
        current = [];
      }
      // Look ahead: another blockquote continues the quoted header; anything else starts the reply body.
      let lookahead = index + 1;
      while (lookahead < lines.length && lines[lookahead].trim() === "") lookahead += 1;
      if (lookahead < lines.length && /^>(?:[ \t]|$)/.test(lines[lookahead])) {
        index = lookahead;
        continue;
      }
      index = lookahead;
      break;
    }
    break;
  }

  if (current.length > 0) quotes.push(current.join("\n"));
  const body = lines.slice(index).join("\n").trim();
  return { quotes, body };
}

interface ComposerQuotesState {
  byTarget: Record<string, ComposerQuote[]>;
  /** Incremented whenever a quote is targeted at a composer so it focuses its box. */
  focusNonce: Record<string, number>;
  addQuote: (target: string, rawText: string) => boolean;
  removeQuote: (target: string, id: string) => void;
  takeQuotes: (target: string) => ComposerQuote[];
  restoreQuotes: (target: string, quotes: readonly ComposerQuote[]) => void;
  clearTarget: (target: string) => void;
}

export const useComposerQuotesStore = create<ComposerQuotesState>((set, get) => ({
  byTarget: {},
  focusNonce: {},

  addQuote: (target, rawText) => {
    const text = normalizeQuoteText(rawText);
    if (!text) return false;
    set((state) => {
      const existing = state.byTarget[target] ?? [];
      const duplicate = existing.some((quote) => quote.text === text);
      const nextList = duplicate ? existing : [...existing, { id: newQuoteId(), text }];
      return {
        byTarget: duplicate ? state.byTarget : { ...state.byTarget, [target]: nextList },
        focusNonce: { ...state.focusNonce, [target]: (state.focusNonce[target] ?? 0) + 1 },
      };
    });
    return true;
  },

  removeQuote: (target, id) => {
    set((state) => {
      const existing = state.byTarget[target];
      if (!existing) return state;
      const filtered = existing.filter((quote) => quote.id !== id);
      if (filtered.length === existing.length) return state;
      const next = { ...state.byTarget };
      if (filtered.length > 0) next[target] = filtered;
      else delete next[target];
      return { byTarget: next };
    });
  },

  takeQuotes: (target) => {
    const held = get().byTarget[target] ?? [];
    if (held.length === 0) return [];
    set((state) => {
      const next = { ...state.byTarget };
      delete next[target];
      return { byTarget: next };
    });
    return held;
  },

  restoreQuotes: (target, quotes) => {
    if (quotes.length === 0) return;
    set((state) => {
      const current = state.byTarget[target] ?? [];
      const seen = new Set(current.map((item) => item.id));
      const merged = [...quotes.filter((item) => !seen.has(item.id)), ...current];
      return { byTarget: { ...state.byTarget, [target]: merged } };
    });
  },

  clearTarget: (target) => {
    set((state) => {
      if (!(target in state.byTarget)) return state;
      const next = { ...state.byTarget };
      delete next[target];
      return { byTarget: next };
    });
  },
}));

/**
 * Open the Agentic IDE right-hand Side Chat tab with the selected passage
 * attached as a compact quote chip in its composer.
 */
export function openSideChatWithQuote(rawText: string): boolean {
  const added = useComposerQuotesStore.getState().addQuote(SIDE_CHAT_QUOTE_KEY, rawText);
  if (!added) return false;
  useIdeSidePanelStore.getState().openTab("chat");
  return true;
}
