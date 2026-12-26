import { compactTitle } from "./threadModel";

/**
 * Tracks when a coding thread receives a freshly generated native CLI title so
 * the UI can reveal it once with a crisp hand-typed animation — never on
 * initial app load, never on folder re-expand, and never on manual renames.
 */

export interface TitleReveal {
  title: string;
  startedAt: number;
  durationMs: number;
}

/** How long the slim typing caret softly fades out after the final character lands. */
export const CARET_LINGER_MS = 180;

/** Target pacing per character, bounded so short and long titles both feel snappy. */
const MS_PER_CHAR = 24;
const MIN_DURATION_MS = 260;
const MAX_DURATION_MS = 680;
const MAX_TRACKED = 1000;

const seenCliTitle = new Map<string, string>();
const activeReveals = new Map<string, TitleReveal>();

function nowMs(): number {
  return typeof performance !== "undefined" ? performance.now() : Date.now();
}

export function revealDurationMs(title: string): number {
  const count = Array.from(title).length;
  return Math.max(MIN_DURATION_MS, Math.min(MAX_DURATION_MS, count * MS_PER_CHAR));
}

/**
 * How many characters of `title` should be visible `elapsedMs` into a reveal.
 * Uses a gentle ease-out curve so typing starts briskly and settles naturally.
 */
export function revealedCharCount(title: string, elapsedMs: number, durationMs: number): number {
  const total = Array.from(title).length;
  if (total === 0) return 0;
  if (elapsedMs <= 0) return 1;
  if (durationMs <= 0 || elapsedMs >= durationMs) return total;
  const t = elapsedMs / durationMs;
  const eased = 1 - Math.pow(1 - t, 1.25);
  return Math.max(1, Math.min(total, Math.ceil(eased * total)));
}

/**
 * Record the latest `cli_title` observed for `sessionId` and return the active
 * typewriter reveal when a new native title has just arrived (or is still
 * playing). Returns `null` on first observation, on manual renames, and once
 * the reveal has finished.
 */
export function observeThreadTitle(
  sessionId: string,
  cliTitle: string | undefined,
  now: number = nowMs(),
): TitleReveal | null {
  if (!sessionId) return null;
  const clean = compactTitle((cliTitle ?? "").trim());
  const prev = seenCliTitle.get(sessionId);

  if (prev === undefined) {
    if (seenCliTitle.size >= MAX_TRACKED) {
      const oldest = seenCliTitle.keys().next().value;
      if (oldest !== undefined) seenCliTitle.delete(oldest);
    }
    seenCliTitle.set(sessionId, clean);
    return null;
  }

  if (prev !== clean) {
    seenCliTitle.set(sessionId, clean);
    if (clean) {
      activeReveals.set(sessionId, {
        title: clean,
        startedAt: now,
        durationMs: revealDurationMs(clean),
      });
    } else {
      activeReveals.delete(sessionId);
    }
  }

  const current = activeReveals.get(sessionId);
  if (!current) return null;
  if (now - current.startedAt >= current.durationMs + CARET_LINGER_MS) {
    activeReveals.delete(sessionId);
    return null;
  }
  return current;
}

/** Clear module-level reveal state (for deterministic unit tests). */
export function resetThreadTitleRevealsForTests(): void {
  seenCliTitle.clear();
  activeReveals.clear();
}
