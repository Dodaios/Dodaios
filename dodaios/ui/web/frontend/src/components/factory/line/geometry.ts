import type { Node } from "./choreo";

/**
 * The measures of a production line, in its own frame: +x runs down the line
 * from the tram stop, +z is the walkway side, y is height above the stop.
 * Every machine, belt and deck reads its place from here, so a gripper's jaw
 * and the lug it closes on can never drift apart.
 */

/** Deck levels: the stop and first machines, the inspection level, the bench. */
export const LEVEL_0 = 0;
export const LEVEL_1 = 6;
export const LEVEL_2 = 13;

/** Top of a belt or roller table above its deck. */
export const BELT_TOP = 0.95;
export const BELT_WIDTH = 1.3;

/** Where the incline starts and ends. */
export const INCLINE_X0 = 28;
export const INCLINE_X1 = 46;

/** The x of every resting place on the belts. */
export const NODE_X: Record<"cast" | "queue" | "press" | "inspect" | "pick", number> = {
  cast: 12, queue: 18.2, press: 22, inspect: 52, pick: 60.5,
};

/** The lift's cradle, its travel, and the bench's dock. */
export const LIFT_X = 68;
export const LIFT_TRAVEL = LEVEL_2 - LEVEL_1;
export const BENCH_X = 59;

/** The walkway beside the belt. */
export const WALK_Z0 = 1.55;
export const WALK_Z1 = 4.5;
/** The deck's full width. */
export const DECK_Z0 = -3.8;
export const DECK_Z1 = 4.8;

/** The carrier: a sled with a tilting bed for the plate. */
export const SLED = {
  length: 1.62,
  width: 0.96,
  /** Bed top above the belt. */
  bed: 0.34,
  /** Half the distance between the two lifting lugs, and their height above the belt. */
  lugX: 0.74,
  lugY: 0.56,
  lugRadius: 0.035,
} as const;

/** The plate: its face is `width` by `height`; it lies flat on the bed or stands on its hinge. */
export const PLATE = { width: 1.24, height: 0.82, thickness: 0.07 } as const;

/** How far the bed tilts up to show the plate, in radians. */
export const BED_SHOWN = 1.22;

/** Height of the belt line above the line's origin at a given x. */
export function beltHeight(x: number): number {
  if (x <= INCLINE_X0) return LEVEL_0 + BELT_TOP;
  if (x >= INCLINE_X1) return LEVEL_1 + BELT_TOP;
  return LEVEL_0 + BELT_TOP + ((x - INCLINE_X0) / (INCLINE_X1 - INCLINE_X0)) * (LEVEL_1 - LEVEL_0);
}

/** Height of the walkway beside the belt at a given x. */
export function walkHeight(x: number): number {
  return beltHeight(x) - BELT_TOP;
}

export interface SledPose {
  x: number;
  y: number;
  z: number;
  /** Nose-up tilt on the incline. */
  pitch: number;
}

/** A sled on the belts at x: it rests on two points, so it turns onto the incline smoothly. */
export function sledOnBelt(x: number, out: SledPose): SledPose {
  const reach = SLED.length * 0.36;
  const front = beltHeight(x + reach);
  const rear = beltHeight(x - reach);
  out.x = x;
  out.y = (front + rear) / 2;
  out.z = 0;
  out.pitch = Math.atan2(front - rear, reach * 2);
  return out;
}

/** Smooth start and stop for a travel between two places. */
export function ease(t: number): number {
  const clamped = Math.min(1, Math.max(0, t));
  return clamped * clamped * (3 - 2 * clamped);
}

/** A ramp from 0 to 1 between two moments of an operation, eased. */
export function span(t: number, from: number, to: number): number {
  return ease((t - from) / (to - from));
}

/** The x of a node that lies on the belts, or null for the lift and the bench. */
export function beltX(node: Node): number | null {
  return node in NODE_X ? NODE_X[node as keyof typeof NODE_X] : null;
}

/**
 * Where the operator of a machine stands: on the walkway's inner edge, on the
 * side the piece comes from. The console is on the other side, so a person
 * reading it sees the machine and its operator and has neither in the way.
 */
export function operatorSpot(node: Node): { x: number; y: number; z: number } {
  switch (node) {
    case "cast": return { x: NODE_X.cast - 2.5, y: LEVEL_0, z: WALK_Z0 + 0.6 };
    case "queue":
    case "press": return { x: NODE_X.press - 2.6, y: LEVEL_0, z: WALK_Z0 + 0.6 };
    case "inspect": return { x: NODE_X.inspect - 2.8, y: LEVEL_1, z: WALK_Z0 + 0.6 };
    case "pick": return { x: NODE_X.pick - 2.6, y: LEVEL_1, z: WALK_Z0 + 0.6 };
    case "cradle": return { x: LIFT_X + 1.9, y: LEVEL_1, z: WALK_Z0 + 2.3 };
    case "top": return { x: LIFT_X + 1.9, y: LEVEL_2, z: WALK_Z0 + 2.3 };
    default: return { x: BENCH_X - 2.6, y: LEVEL_2, z: WALK_Z0 + 0.75 };
  }
}
