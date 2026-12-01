import type { Carrier } from "../line/choreo";
import type { ViewMode } from "../world/player";

/**
 * What the Factory remembers while the person is somewhere else in the app.
 *
 * Leaving the Factory tears the 3D world down (it must give its WebGL context
 * back). Coming back must not restart anything: each carrier is where it was,
 * the lines serve the same threads, and the person stands where they left.
 * The same record is kept in the session's storage, so a reloaded window
 * comes back to the same place.
 */

export interface PersonMemory {
  x: number;
  y: number;
  z: number;
  yaw: number;
  pitch: number;
  view: ViewMode;
  /** The person rides the tram. */
  aboard: boolean;
}

export interface FactoryMemory {
  /** Each line's thread, by line index. */
  lines: (string | null)[];
  /** Every carrier by its order id. */
  carriers: Record<string, Carrier>;
  /** Orders whose recorded run the person has already been shown. */
  shown: string[];
  person: PersonMemory | null;
  /** The thread the person follows. */
  followed: string | null;
  /** Where the tram is on its track. */
  tram: { angle: number; target: number; down: boolean; docked: number | null } | null;
}

const STORAGE_KEY = "dodaios.factory.memory.v1";
const MAX_CARRIERS = 40;

function empty(): FactoryMemory {
  return { lines: [], carriers: {}, shown: [], person: null, followed: null, tram: null };
}

function load(): FactoryMemory {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return empty();
    const parsed = JSON.parse(raw) as Partial<FactoryMemory>;
    return {
      lines: Array.isArray(parsed.lines) ? parsed.lines : [],
      carriers: parsed.carriers && typeof parsed.carriers === "object" ? parsed.carriers : {},
      shown: Array.isArray(parsed.shown) ? parsed.shown : [],
      person: parsed.person ?? null,
      followed: typeof parsed.followed === "string" ? parsed.followed : null,
      tram: parsed.tram ?? null,
    };
  } catch {
    // A storage that cannot be read only means a first visit.
    return empty();
  }
}

let memory: FactoryMemory | null = null;

export function recall(): FactoryMemory {
  if (!memory) memory = load();
  return memory;
}

export function remember(next: FactoryMemory): void {
  const carriers = Object.entries(next.carriers).slice(-MAX_CARRIERS);
  memory = { ...next, carriers: Object.fromEntries(carriers), shown: next.shown.slice(-200) };
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(memory));
  } catch {
    // Without storage the memory still holds for this page.
  }
}

/** Forget everything: a test, or the person asked to start over. */
export function forget(): void {
  memory = empty();
  try {
    sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // Nothing was stored, so nothing is left behind.
  }
}
