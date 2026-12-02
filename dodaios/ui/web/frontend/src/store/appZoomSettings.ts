/**
 * Whole-app zoom: whether the keys are on, which chords they are, and the
 * current level.
 *
 * Stored in the browser's own storage, like the quick switcher: zoom lives
 * entirely inside the window and the backend never needs to know it. Every
 * window of the app shares one origin, so a level set in one window reaches
 * the others through the `storage` event — the same way a browser zooms every
 * tab of one site together.
 *
 * An unreadable value falls back to "on, platform default chords, the start
 * level for this screen" (`defaultAppZoomLevel`).
 *
 * The start level is settled ONCE per profile and then stored like a level the
 * person picked (`seeded`). It must not be worked out again on a later load:
 * the engine zoom shrinks the screen's CSS width, so a second reading on the
 * same monitor could come out on the other side of the line.
 */
import { create } from "zustand";
import {
  APP_ZOOM_INTENTS,
  defaultAppZoomBindings,
  defaultAppZoomLevel,
  snapAppZoom,
  type AppZoomBindings,
  type AppZoomIntent,
} from "@/lib/appZoom";

export const APP_ZOOM_STORAGE_KEY = "jarvis.appZoom.v1";

interface StoredAppZoom {
  enabled: boolean;
  /** "" means deliberately unassigned (the row's clear button). */
  bindings: AppZoomBindings;
  level: number;
  /** The level this screen starts at, settled once; "Reset" goes back to it. */
  start: number;
  /**
   * The start level for this screen has been settled. Storage written before
   * 2026-12-01 has no such mark; there, 100 % is taken as "never picked".
   */
  seeded: boolean;
}

function defaults(): StoredAppZoom {
  const start = defaultAppZoomLevel();
  return { enabled: true, bindings: defaultAppZoomBindings(), level: start, start, seeded: false };
}

export function readAppZoomSettings(): StoredAppZoom {
  try {
    const raw = window.localStorage.getItem(APP_ZOOM_STORAGE_KEY);
    if (!raw) return defaults();
    const parsed = JSON.parse(raw) as Partial<StoredAppZoom>;
    const fallback = defaultAppZoomBindings();
    const bindings = { ...fallback };
    for (const intent of APP_ZOOM_INTENTS) {
      const value = parsed.bindings?.[intent];
      if (typeof value === "string") bindings[intent] = value;
    }
    const seeded = parsed.seeded === true;
    const stored = typeof parsed.level === "number" ? snapAppZoom(parsed.level) : null;
    const start = typeof parsed.start === "number" ? snapAppZoom(parsed.start) : defaultAppZoomLevel();
    // A level other than 100 % was picked by hand, with or without the mark.
    const picked = stored !== null && (seeded || stored !== 1);
    return {
      enabled: typeof parsed.enabled === "boolean" ? parsed.enabled : true,
      bindings,
      level: picked ? stored : start,
      start,
      // Storage from the first day of `seeded` has no start level yet: settle it with the rest.
      seeded: seeded && typeof parsed.start === "number",
    };
  } catch {
    return defaults();
  }
}

function write(value: StoredAppZoom): void {
  try {
    window.localStorage.setItem(APP_ZOOM_STORAGE_KEY, JSON.stringify(value));
  } catch {
    /* storage unavailable — the choice holds for this session only */
  }
}

interface AppZoomSettingsState extends StoredAppZoom {
  setEnabled: (enabled: boolean) => void;
  setBinding: (intent: AppZoomIntent, combo: string) => void;
  setLevel: (level: number) => void;
}

export const useAppZoomSettings = create<AppZoomSettingsState>((set, get) => {
  const persist = (patch: Partial<StoredAppZoom>) => {
    const { enabled, bindings, level, start } = { ...get(), ...patch };
    write({ enabled, bindings, level, start, seeded: true });
    set({ ...patch, seeded: true });
  };
  const initial = readAppZoomSettings();
  // Settle the start level now, while the window still stands at the engine's own 100 %.
  if (!initial.seeded) write({ ...initial, seeded: true });
  return {
    ...initial,
    seeded: true,
    setEnabled: (enabled) => persist({ enabled }),
    setBinding: (intent, combo) =>
      persist({ bindings: { ...get().bindings, [intent]: combo.trim().toLowerCase() } }),
    setLevel: (level) => persist({ level: snapAppZoom(level) }),
  };
});

// Another window changed it: take the new value over.
if (typeof window !== "undefined") {
  window.addEventListener("storage", (event) => {
    if (event.key === APP_ZOOM_STORAGE_KEY) {
      useAppZoomSettings.setState(readAppZoomSettings());
    }
  });
}
