import { create } from "zustand";

import type { Activity } from "@/components/agentchat/activity/activityModel";
import { ONE_SHOT_MS } from "@/lib/petStates";
import {
  DEFAULT_EXPRESSIVENESS,
  GESTURE_COOLDOWN_MS,
  GESTURE_FALLBACK,
  GESTURE_MS,
  MIN_GESTURE_GAP_MS,
  RESTING,
  gestureAllowed,
  resolveBase,
  shownFor,
  type Expressiveness,
  type Gesture,
  type PresenceReason,
  type PresenceShown,
  type PresenceSignals,
  type Transient,
} from "@/lib/presence";

/** Last greeting, kept across reloads: a rebuilt bundle reloads the window. */
const GREETED_KEY = "jarvis.presence.greetedAt.v1";

function readGreetedAt(): number {
  try {
    const value = Number(localStorage.getItem(GREETED_KEY));
    return Number.isFinite(value) ? value : 0;
  } catch {
    return 0; // storage is a convenience: without it a reload may greet again
  }
}

function writeGreetedAt(at: number): void {
  try {
    localStorage.setItem(GREETED_KEY, String(at));
  } catch {
    // Without storage the cooldown still holds for this window's lifetime.
  }
}

interface PresenceStore {
  signals: PresenceSignals;
  /** The running turn's paced step, for the words under the assistant's name. */
  step: Activity | null;
  /** Hand-offs still working on an earlier request (0 = none or unknown). */
  backgroundCount: number;
  transient: Transient | null;
  level: Expressiveness;
  lastGestureAt: number;
  lastByGesture: Partial<Record<Gesture, number>>;
  /** A nod owed for work that finished while the window was hidden. */
  nodOwed: boolean;
  setSignals: (patch: Partial<PresenceSignals>) => void;
  setStep: (step: Activity | null, backgroundCount: number) => void;
  setLevel: (level: Expressiveness) => void;
  /** Play a gesture now if the level, its cooldown and the gap allow; true when it starts. */
  play: (gesture: Gesture, now?: number) => boolean;
  /** A turn's outcome: success or error, held for the pet's one-shot time. */
  outcome: (row: "success" | "error", now?: number) => void;
  oweNod: () => void;
  /** Pay a nod owed from while the window was hidden. */
  settleNod: (now?: number) => void;
  /** Back to a fresh window (tests). */
  reset: () => void;
}

let transientTimer: ReturnType<typeof setTimeout> | null = null;
let transientKey = 0;

function initial() {
  return {
    signals: RESTING,
    step: null,
    backgroundCount: 0,
    transient: null,
    level: DEFAULT_EXPRESSIVENESS,
    lastGestureAt: 0,
    lastByGesture: { greet: readGreetedAt() } as Partial<Record<Gesture, number>>,
    nodOwed: false,
  };
}

export const usePresenceStore = create<PresenceStore>((set, get) => {
  /** Show `row` (and `gesture`) until `until`, then hand back to the base row. */
  function hold(row: Transient["row"], gesture: Gesture | null, ms: number, now: number) {
    transientKey += 1;
    const transient: Transient = { row, gesture, key: transientKey, until: now + ms };
    if (transientTimer) clearTimeout(transientTimer);
    transientTimer = setTimeout(() => {
      transientTimer = null;
      if (get().transient?.key === transient.key) set({ transient: null });
    }, ms);
    set({ transient });
  }

  return {
    ...initial(),
    setSignals: (patch) => {
      const current = get().signals;
      let changed = false;
      for (const key of Object.keys(patch) as (keyof PresenceSignals)[]) {
        if (current[key] !== patch[key]) changed = true;
      }
      if (changed) set({ signals: { ...current, ...patch } });
    },
    setStep: (step, backgroundCount) => {
      if (get().step !== step || get().backgroundCount !== backgroundCount) set({ step, backgroundCount });
    },
    setLevel: (level) => set({ level }),
    play: (gesture, now = Date.now()) => {
      const state = get();
      if (!gestureAllowed(gesture, state.level)) return false;
      if (now - state.lastGestureAt < MIN_GESTURE_GAP_MS) return false;
      const last = state.lastByGesture[gesture] ?? 0;
      if (last && now - last < GESTURE_COOLDOWN_MS[gesture]) return false;
      // A gesture never cuts a turn's outcome short.
      if (state.transient && state.transient.gesture === null && state.transient.until > now) return false;
      if (gesture === "greet") writeGreetedAt(now);
      set({ lastGestureAt: now, lastByGesture: { ...state.lastByGesture, [gesture]: now } });
      hold(GESTURE_FALLBACK[gesture], gesture, GESTURE_MS[gesture], now);
      return true;
    },
    outcome: (row, now = Date.now()) => {
      hold(row, null, ONE_SHOT_MS[row], now);
    },
    oweNod: () => {
      if (!get().nodOwed) set({ nodOwed: true });
    },
    settleNod: (now = Date.now()) => {
      if (!get().nodOwed) return;
      set({ nodOwed: false });
      get().play("nod", now);
    },
    reset: () => {
      if (transientTimer) clearTimeout(transientTimer);
      transientTimer = null;
      set(initial());
    },
  };
});

/** The lasting row and why, from the current signals. */
export function usePresenceBase(): { row: PresenceShown["state"]; reason: PresenceReason } {
  const signals = usePresenceStore((s) => s.signals);
  return resolveBase(signals);
}

/** What every reactive face shows right now. */
export function usePresenceShown(): PresenceShown {
  const signals = usePresenceStore((s) => s.signals);
  const transient = usePresenceStore((s) => s.transient);
  return shownFor(resolveBase(signals), transient, Date.now());
}

/**
 * The face's reaction to one bus event (FR-06, FR-09): perk up at the wake
 * word, celebrate an achievement or a finished mission, nod when background
 * work is done, look concerned when the brain fails. Work that ends while the
 * window is hidden owes a single nod for the person's return (FR-11).
 */
export function presenceOnBusEvent(name: string, payload: unknown): void {
  const p = (payload && typeof payload === "object" ? payload : {}) as Record<string, unknown>;
  const store = usePresenceStore.getState();
  const hidden = typeof document !== "undefined" && document.visibilityState === "hidden";
  const finished = (gesture: Gesture) => (hidden ? store.oweNod() : store.play(gesture));
  switch (name) {
    case "WakeWordDetected":
      store.play("perk");
      return;
    case "AchievementUnlocked":
      finished("celebrate");
      return;
    case "MissionCompleted":
      if (p.status === "approved") finished("celebrate");
      else if (p.status === "failed" && !hidden) store.play("concern");
      return;
    case "JarvisAgentBackgroundCompleted":
      if (p.success === true) finished("nod");
      else if (!hidden) store.play("concern");
      return;
    case "AgentAttentionChanged":
      if (p.transition === "done") finished("nod");
      return;
    case "ErrorOccurred":
      // The brain failed a turn; the per-gesture cooldown keeps a burst to one look.
      if (!hidden && (p.layer === "brain" || p.source_layer === "brain")) store.play("concern");
      return;
    default:
  }
}
