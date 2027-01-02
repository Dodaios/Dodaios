/**
 * Keyboard Up/Down sent-message history navigation for chat composers.
 *
 * Works across every chat surface and coding-agent runner: pressing ArrowUp
 * on the first line recalls previously sent prompts while stashing the user's
 * current in-progress draft; pressing ArrowDown steps forward and restores
 * the exact in-progress draft once past the newest entry.
 */

export const COMPOSER_HISTORY_STORAGE_KEY = "dodaios.composer.history.v1";
export const MAX_HISTORY_ENTRIES = 50;

type PersistedHistoryMap = Record<string, string[]>;

function readHistoryStorage(): PersistedHistoryMap {
  try {
    if (typeof window === "undefined" || !window.localStorage) return {};
    const raw = window.localStorage.getItem(COMPOSER_HISTORY_STORAGE_KEY);
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    return parsed as PersistedHistoryMap;
  } catch {
    return {};
  }
}

function writeHistoryStorage(map: PersistedHistoryMap): void {
  try {
    if (typeof window === "undefined" || !window.localStorage) return;
    window.localStorage.setItem(COMPOSER_HISTORY_STORAGE_KEY, JSON.stringify(map));
  } catch {
    // Ignore storage quota / private-mode errors gracefully.
  }
}

/** Return ``true`` when the caret sits on the first line of ``text``. */
export function canNavigateHistoryUp(text: string, caret: number): boolean {
  const clamped = Math.max(0, Math.min(caret, text.length));
  return !text.slice(0, clamped).includes("\n");
}

/** Return ``true`` when the caret sits on the last line of ``text``. */
export function canNavigateHistoryDown(text: string, caret: number): boolean {
  const clamped = Math.max(0, Math.min(caret, text.length));
  return !text.slice(clamped).includes("\n");
}

/** Read persisted sent-message history for a thread key. */
export function getSentHistory(threadKey: string): string[] {
  const map = readHistoryStorage();
  const entries = map[threadKey];
  if (!Array.isArray(entries)) return [];
  return entries.filter((item): item is string => typeof item === "string" && item.length > 0);
}

/** Append a sent message to ``threadKey``'s history (deduping consecutive duplicates). */
export function recordSentMessage(threadKey: string, text: string): string[] {
  const trimmed = text.trim();
  if (!trimmed) return getSentHistory(threadKey);
  const map = readHistoryStorage();
  const current = Array.isArray(map[threadKey]) ? map[threadKey] : [];
  if (current[current.length - 1] === trimmed) return current;
  const next = [...current, trimmed].slice(-MAX_HISTORY_ENTRIES);
  map[threadKey] = next;
  writeHistoryStorage(map);
  return next;
}

/** Clear persisted sent-message history for ``threadKey``. */
export function clearSentHistory(threadKey: string): void {
  const map = readHistoryStorage();
  if (threadKey in map) {
    delete map[threadKey];
    writeHistoryStorage(map);
  }
}

/**
 * Stateful Up/Down history navigator that preserves the current in-progress
 * draft while browsing older sent messages and restores it on return.
 */
export class ComposerHistoryNavigator {
  private entries: string[];
  private cursor = -1;
  private stashedDraft = "";
  private readonly threadKey: string | null;

  constructor(initialEntries: readonly string[] = [], threadKey: string | null = null) {
    this.threadKey = threadKey;
    const loaded = threadKey ? getSentHistory(threadKey) : [];
    this.entries = initialEntries.length > 0 ? [...initialEntries] : loaded;
  }

  get size(): number {
    return this.entries.length;
  }

  get isNavigating(): boolean {
    return this.cursor !== -1;
  }

  record(text: string): void {
    const trimmed = text.trim();
    if (!trimmed) return;
    if (this.entries[this.entries.length - 1] !== trimmed) {
      this.entries = [...this.entries, trimmed].slice(-MAX_HISTORY_ENTRIES);
    }
    if (this.threadKey) {
      this.entries = recordSentMessage(this.threadKey, trimmed);
    }
    this.resetCursor();
  }

  resetCursor(): void {
    this.cursor = -1;
    this.stashedDraft = "";
  }

  /** Step backward into older sent messages; saves ``currentDraft`` on the first step. */
  navigateUp(currentDraft: string): string | null {
    if (this.entries.length === 0) return null;
    if (this.cursor === -1) {
      this.stashedDraft = currentDraft;
      this.cursor = this.entries.length - 1;
      return this.entries[this.cursor];
    }
    if (this.cursor > 0) {
      this.cursor -= 1;
    }
    return this.entries[this.cursor];
  }

  /** Step forward toward newer sent messages, restoring the stashed draft at the bottom. */
  navigateDown(): string | null {
    if (this.cursor === -1) return null;
    if (this.cursor < this.entries.length - 1) {
      this.cursor += 1;
      return this.entries[this.cursor];
    }
    const restored = this.stashedDraft;
    this.resetCursor();
    return restored;
  }
}
