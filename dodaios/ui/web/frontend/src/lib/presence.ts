/**
 * The assistant's presence: what its face shows, decided in one place
 * (docs/features/assistant-presence/spec.md).
 *
 * Producers report *signals* (the voice, the turn on stage, the person typing,
 * the person away); `resolveBase` turns them into the one lasting row every
 * reactive surface plays. Short moments on top of it (a greeting, a nod, a
 * turn's outcome) are *transients*: a row to show for a while, and for a
 * motion pet that has one, a gesture clip to play instead. This file is pure,
 * so the order of priorities and the signal → row table are pinned by tests.
 */
import type { ActivityFamily } from "@/components/agentchat/activity/activityModel";
import type { PetState } from "@/lib/petStates";
import type { VoiceState } from "@/store/events";

/**
 * Optional one-shot gestures a motion pet may carry. A pet without the clip
 * plays the gesture's fallback row for the same time, so every pet reacts.
 * `fidget` is the idle variant: a pet without variants simply stays idle.
 */
export const GESTURES = ["greet", "nod", "celebrate", "concern", "curious", "perk", "fidget"] as const;
export type Gesture = (typeof GESTURES)[number];

export const GESTURE_FALLBACK: Readonly<Record<Gesture, PetState>> = {
  greet: "success",
  nod: "success",
  celebrate: "success",
  concern: "error",
  curious: "thinking",
  perk: "listening",
  fidget: "idle",
};

/** How long a gesture holds the face, in milliseconds (a clip is cut there). */
export const GESTURE_MS: Readonly<Record<Gesture, number>> = {
  greet: 3200,
  nod: 1800,
  celebrate: 3200,
  concern: 2400,
  curious: 2200,
  perk: 1400,
  fidget: 6000,
};

/** How lively the face is: `calm` keeps only outcomes, `lively` fidgets more. */
export const EXPRESSIVENESS = ["calm", "normal", "lively"] as const;
export type Expressiveness = (typeof EXPRESSIVENESS)[number];
export const DEFAULT_EXPRESSIVENESS: Expressiveness = "normal";

export function isExpressiveness(value: unknown): value is Expressiveness {
  return typeof value === "string" && (EXPRESSIVENESS as readonly string[]).includes(value);
}

/** Gestures the face plays on its own initiative; `calm` plays none of them. */
const SPONTANEOUS: ReadonlySet<Gesture> = new Set(["greet", "curious", "perk", "fidget"]);

export function gestureAllowed(gesture: Gesture, level: Expressiveness): boolean {
  return level !== "calm" || !SPONTANEOUS.has(gesture);
}

/** Seconds between two idle variants, as a `[min, max]` range; null = never. */
export function fidgetRange(level: Expressiveness): [number, number] | null {
  if (level === "calm") return null;
  return level === "lively" ? [12, 30] : [25, 60];
}

/** The quiet time each gesture needs before it may play again. */
export const GESTURE_COOLDOWN_MS: Readonly<Record<Gesture, number>> = {
  greet: 2 * 60 * 60_000,
  nod: 60_000,
  celebrate: 60_000,
  concern: 60_000,
  curious: 60_000,
  perk: 20_000,
  fidget: 0,
};

/** No two gestures start closer together than this. */
export const MIN_GESTURE_GAP_MS = 4000;

/** What the producers report. Every field has a resting default. */
export interface PresenceSignals {
  /** The backend answers. */
  connected: boolean;
  /** The voice engine is still starting (with `connected` false). */
  booting: boolean;
  voice: VoiceState;
  /** A call is live or connecting. */
  onCall: boolean;
  /** A card waits for the person's answer. */
  needsPerson: boolean;
  /** The person is writing in a composer. */
  typing: boolean;
  /** The running turn on stage: its activity family, `pending` before the first step. */
  activity: ActivityFamily | "pending" | null;
  /** Hand-offs or another chat still work for the assistant. */
  background: boolean;
  /** The person has been away from the window for a while. */
  away: boolean;
  /** Late at night and nothing runs: the face may doze. */
  drowsy: boolean;
}

export const RESTING: PresenceSignals = {
  connected: true,
  booting: false,
  voice: "idle",
  onCall: false,
  needsPerson: false,
  typing: false,
  activity: null,
  background: false,
  away: false,
  drowsy: false,
};

/** The row that mirrors what the voice is doing; thinking thinks, everywhere. */
export function rowForVoice(voice: VoiceState): PetState {
  switch (voice) {
    case "listening":
      return "listening";
    case "thinking":
      return "thinking";
    case "connecting":
      return "working";
    case "speaking":
      return "talking";
    case "error":
      return "error";
    case "paused":
      return "sleeping";
    default:
      return "idle";
  }
}

/**
 * The row for one step of a running turn, in the activity line's verb
 * families: it thinks while the line says "Thinking", looks things up while
 * it searches, reads or browses, talks while the reply streams in, waits on
 * the person with a listening face, and works for every other tool.
 */
export function rowForActivity(family: ActivityFamily | "pending" | null): PetState {
  switch (family) {
    case null:
      return "idle";
    case "pending":
    case "thinking":
      return "thinking";
    case "composing":
      return "talking";
    case "searching":
    case "reading":
    case "browsing":
    case "recalling":
      return "searching";
    case "waiting":
      return "listening";
    default:
      return "working";
  }
}

/** Which signal decided the base row, for the panel line and for tests. */
export type PresenceReason =
  | "starting"
  | "offline"
  | "call"
  | "waiting"
  | "working"
  | "typing"
  | "background"
  | "away"
  | "drowsy"
  | "idle";

/**
 * The lasting row, highest priority first (spec FR-04): the app is not
 * there › a call › the person must answer › a turn runs › the person types ›
 * work in the background › the person is away or it is late › rest.
 *
 * A turn outranks typing so a reply in progress never stops to look at the
 * keyboard (AC-05).
 */
export function resolveBase(s: PresenceSignals): { row: PetState; reason: PresenceReason } {
  if (!s.connected) return s.booting ? { row: "idle", reason: "starting" } : { row: "sleeping", reason: "offline" };
  if (s.onCall) return { row: rowForVoice(s.voice), reason: "call" };
  if (s.needsPerson) return { row: "listening", reason: "waiting" };
  if (s.activity !== null) return { row: rowForActivity(s.activity), reason: "working" };
  // The wake word or a spoken question outside a call still moves the face.
  if (s.voice !== "idle") return { row: rowForVoice(s.voice), reason: "call" };
  if (s.typing) return { row: "listening", reason: "typing" };
  if (s.background) return { row: "working", reason: "background" };
  if (s.away) return { row: "sleeping", reason: "away" };
  if (s.drowsy) return { row: "sleeping", reason: "drowsy" };
  return { row: "idle", reason: "idle" };
}

/** A short moment over the base row. */
export interface Transient {
  /** The row a pet without the gesture clip plays meanwhile. */
  row: PetState;
  /** For a motion pet: the gesture clip to play instead, when it has one. */
  gesture: Gesture | null;
  /** Bumps on every new transient so a replay restarts the clip. */
  key: number;
  until: number;
}

/** What a face shows right now. */
export interface PresenceShown {
  state: PetState;
  gesture: Gesture | null;
  /** Changes whenever a new gesture or outcome starts. */
  key: number;
}

/** Reasons whose face a transient must not cover: a call, or a card waiting on the person. */
const HOLDS: ReadonlySet<PresenceReason> = new Set(["call", "waiting"]);

export function shownFor(
  base: { row: PetState; reason: PresenceReason },
  transient: Transient | null,
  now: number,
): PresenceShown {
  if (transient && transient.until > now && !HOLDS.has(base.reason)) {
    // An idle variant only replaces an idle face; any real activity wins.
    if (transient.gesture !== "fidget" || base.row === "idle") {
      return { state: transient.row, gesture: transient.gesture, key: transient.key };
    }
  }
  return { state: base.row, gesture: null, key: 0 };
}

/** Hours the face may doze when nothing runs (local time). */
export function isNight(date: Date): boolean {
  const hour = date.getHours();
  return hour >= 23 || hour < 6;
}

/** A person's message ends in a question: the only cue read from text (FR-09, NFR-04). */
export function asksQuestion(text: string): boolean {
  return /[?？¿]\s*$/.test(text.trim());
}
