import type { WorkshopId } from "./data/workshopRouter";

/** Looks a text up in the Factory's strings and fills its `{names}`. */
export type Say = (key: string, vars?: Record<string, string | number>) => string;

/** The places a carrier rests at, in the order of the line. */
export type Node = "cast" | "queue" | "press" | "inspect" | "pick" | "cradle" | "top" | "bench";

/** What a machine does to the carrier; `null` while it only travels or rests. */
export type Operation = "cast" | "press" | "inspect" | "grip" | "lift" | "dock";

/** What is known about an order, as far as the line cares. */
export interface Evidence {
  /** Thread and turn: a new value is a new order. */
  orderId: string;
  /** The output the piece shows (a revision or a produced file), or null before the first. */
  stampId: string | null;
  /** The latest recorded check; `current` when it ran after the latest output. */
  check: { id: string; passed: boolean; current: boolean } | null;
  /** The turn ended well: only then is the piece delivered to the bench. */
  delivered: boolean;
}

export interface Carrier {
  orderId: string;
  /** Where it rests, or where it left from while it moves. */
  node: Node;
  /** Where it is going; equal to `node` at rest and during a machine's work in place. */
  to: Node;
  operation: Operation | null;
  /** Seconds into the current move or operation, and its length; 0 at rest. */
  t: number;
  duration: number;
  /** The slab was poured for this order. */
  cast: boolean;
  /** The output the plate carries, and the one a running press is about to stamp. */
  stamped: string | null;
  pending: string | null;
  /** The check whose mark the plate carries. */
  inspected: string | null;
  /** Seconds it has waited on the lift for the person. */
  waited: number;
}

export type ViewMode = "first" | "third";
export type CameraMode = "overview" | "walk" | "tram" | "follow";
export type Quality = "high" | "balanced" | "reduced";
export type PromptAction = "board" | "alight" | "alightNext" | "rideOn" | "call" | "open" | "talk" | "replay";

export interface Prompt {
  action: PromptAction;
  key: "E" | "R" | "F";
  stop?: number;
  sessionId?: string;
}

export interface HudState {
  aboard: boolean;
  view: ViewMode;
  cameraMode: CameraMode;
  activeWorkshop: WorkshopId;
  activeWorkshops: WorkshopId[];
  soundEnabled: boolean;
  ready: boolean;
  stop: number | null;
  level: 0 | 1 | 2;
  sessionId: string | null;
  prompts: Prompt[];
  gettingOff: boolean;
  tram: { atStop: number | null; next: number; down: boolean; leavesIn: number | null };
  looking: boolean;
}

/** A stable number in [0, 1) for a text, e.g. an order's colour from its id. */
export function hashUnit(text: string): number {
  let value = 2166136261;
  for (let index = 0; index < text.length; index += 1) {
    value ^= text.charCodeAt(index);
    value = Math.imul(value, 16777619);
  }
  return ((value >>> 0) % 100_000) / 100_000;
}
