import { BELT_ITEM_MIN_GAP } from "./hallLayout";

/**
 * Deterministic Zero-Overlap Conveyor Belt & Backpressure Solver.
 *
 * Advances physical items along a 1D belt segment `[0, lengthM]` while enforcing
 * strict non-penetration: if the leading item halts at a sensor, robot pick zone,
 * or closed approval gate, every trailing item smoothly queues behind it with
 * `gap >= minGapM`. Items NEVER clip or pass through each other.
 */

export interface BeltItem {
  distanceM: number;
  readonly lengthM: number;
}

export interface BeltStepOptions {
  /** Total belt length in meters. */
  readonly lengthM: number;
  /** Belt linear travel speed in meters/second. */
  readonly speedMS: number;
  /** Minimum clear gap between trailing edge of item i and leading edge of item i+1. */
  readonly minGapM?: number;
  /** Maximum distance the leading item may advance to (e.g. optical pick sensor or closed gate). */
  readonly stopAtM: number;
}

/**
 * Advance all items on one belt by `dt` seconds.
 * Returns the distance the belt surface visually scrolled (0 when the whole belt is stalled).
 */
export function stepConveyorBelt<T extends BeltItem>(
  items: T[],
  dt: number,
  options: BeltStepOptions,
): number {
  const minGap = options.minGapM ?? BELT_ITEM_MIN_GAP;
  if (dt <= 0 || options.speedMS <= 0) return 0;
  if (items.length === 0) return options.speedMS * dt;

  // Sort front-to-back (highest distanceM first) so downstream backpressure propagates cleanly.
  items.sort((a, b) => b.distanceM - a.distanceM);

  const maxStep = options.speedMS * dt;
  let movedAny = false;

  for (let i = 0; i < items.length; i += 1) {
    const item = items[i];
    const halfLen = item.lengthM * 0.5;
    let limit = Math.min(options.stopAtM, options.lengthM - halfLen);

    if (i > 0) {
      const ahead = items[i - 1];
      const maxBehind = ahead.distanceM - (ahead.lengthM * 0.5 + halfLen + minGap);
      limit = Math.min(limit, maxBehind);
    }

    const desired = item.distanceM + maxStep;
    const next = Math.min(desired, limit);
    if (next > item.distanceM + 1e-6) {
      item.distanceM = next;
      movedAny = true;
    }
  }

  return movedAny ? maxStep : 0;
}

/** True when spawning a new item at `spawnM` (default half-length from entry) has full clearance. */
export function canSpawnOnBelt(
  items: readonly BeltItem[],
  itemLengthM: number,
  spawnM = itemLengthM * 0.5 + 0.08,
  minGapM = BELT_ITEM_MIN_GAP,
): boolean {
  for (const existing of items) {
    const minSep = (existing.lengthM + itemLengthM) * 0.5 + minGapM;
    if (Math.abs(existing.distanceM - spawnM) < minSep) return false;
  }
  return true;
}

/** Verify the zero-overlap belt invariant across all items (used in CI physics tests). */
export function findBeltOverlaps(
  items: readonly BeltItem[],
  minGapM = BELT_ITEM_MIN_GAP - 1e-4,
): number {
  let overlaps = 0;
  for (let i = 0; i < items.length; i += 1) {
    for (let j = i + 1; j < items.length; j += 1) {
      const sep = Math.abs(items[i].distanceM - items[j].distanceM);
      const req = (items[i].lengthM + items[j].lengthM) * 0.5 + minGapM;
      if (sep < req) overlaps += 1;
    }
  }
  return overlaps;
}
