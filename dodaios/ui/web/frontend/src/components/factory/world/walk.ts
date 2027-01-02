/**
 * Where a person can stand in the Factory.
 *
 * The world is decks, stairs and platforms over a deep shaft. Each is listed
 * here as a flat or sloped patch in the frame of the structure it belongs to.
 * A step is taken only when it ends on a patch at about the height the person
 * stands at; otherwise the person slides along the edge. So nobody falls into
 * the shaft, and a railing needs no collision of its own. Pure: no rendering.
 */

/** A structure's place in the world: its origin and its turn around the vertical. */
export interface Frame {
  x: number;
  y: number;
  z: number;
  yaw: number;
}

export interface Patch {
  frame: Frame;
  /** The patch's extent in its frame. */
  x0: number;
  x1: number;
  z0: number;
  z1: number;
  /** Height above the frame's origin at `x0` and at `x1`; equal for a flat deck. */
  y0: number;
  y1: number;
  /** A round deck instead of a rectangle: centre (x0, z0), this radius. */
  radius?: number;
  /** A moving platform adds this to its height (a lift's travel). */
  lift?: () => number;
  /** A patch that is only there at times (a tram's doorway while it is docked). */
  open?: () => boolean;
  /** What the patch belongs to, for prompts and for telling where the person is. */
  tag: string;
}

export interface Footing {
  y: number;
  patch: Patch;
}

/** How high a person steps up or down without a stair. */
export const STEP_M = 0.6;
/** Small seam or gap between two platforms a walking stride crosses without snagging. */
export const GAP_BRIDGE_M = 0.55;

const local = { x: 0, z: 0 };

function toLocal(frame: Frame, x: number, z: number): void {
  const dx = x - frame.x;
  const dz = z - frame.z;
  const cos = Math.cos(frame.yaw);
  const sin = Math.sin(frame.yaw);
  local.x = dx * cos - dz * sin;
  local.z = dx * sin + dz * cos;
}

/** A point of a frame in world coordinates. */
export function toWorld(frame: Frame, x: number, y: number, z: number): { x: number; y: number; z: number } {
  const cos = Math.cos(frame.yaw);
  const sin = Math.sin(frame.yaw);
  return { x: frame.x + x * cos + z * sin, y: frame.y + y, z: frame.z - x * sin + z * cos };
}

function heightOn(patch: Patch, x: number, z: number): number | null {
  if (patch.open && !patch.open()) return null;
  toLocal(patch.frame, x, z);
  if (patch.radius !== undefined) {
    if (Math.hypot(local.x - patch.x0, local.z - patch.z0) > patch.radius) return null;
    return patch.frame.y + patch.y0 + (patch.lift?.() ?? 0);
  }
  if (local.x < patch.x0 || local.x > patch.x1 || local.z < patch.z0 || local.z > patch.z1) return null;
  const along = patch.x1 === patch.x0 ? 0 : (local.x - patch.x0) / (patch.x1 - patch.x0);
  return patch.frame.y + patch.y0 + (patch.y1 - patch.y0) * along + (patch.lift?.() ?? 0);
}

/** Whether a point lies on a patch's area (any height), with a margin around it. */
export function overPatch(patch: Patch, x: number, z: number, margin = 0): boolean {
  toLocal(patch.frame, x, z);
  if (patch.radius !== undefined) return Math.hypot(local.x - patch.x0, local.z - patch.z0) <= patch.radius + margin;
  return local.x >= patch.x0 - margin && local.x <= patch.x1 + margin && local.z >= patch.z0 - margin && local.z <= patch.z1 + margin;
}

export class Walk {
  private readonly patches: Patch[] = [];

  /** Every patch, for building what depends on where a person can be. */
  all(): readonly Patch[] {
    return this.patches;
  }

  add(patch: Patch): Patch {
    this.patches.push(patch);
    return patch;
  }

  /** A flat rectangle of deck. */
  deck(frame: Frame, x0: number, x1: number, z0: number, z1: number, y: number, tag: string): Patch {
    return this.add({ frame, x0, x1, z0, z1, y0: y, y1: y, tag });
  }

  /** A stair or ramp that climbs along the frame's x. */
  ramp(frame: Frame, x0: number, x1: number, z0: number, z1: number, y0: number, y1: number, tag: string): Patch {
    return this.add({ frame, x0, x1, z0, z1, y0, y1, tag });
  }

  /**
   * The footing under a point for a person whose feet are at `y`, or null over the void.
   * Of the surfaces within reach the highest wins, as with a real step: a stair that starts
   * on a floor is climbed from its first tread, not walked under.
   */
  footing(x: number, y: number, z: number, reach = STEP_M): Footing | null {
    let best: Footing | null = null;
    for (const patch of this.patches) {
      const height = heightOn(patch, x, z);
      if (height === null || Math.abs(height - y) > reach) continue;
      if (!best || height > best.y + 1e-4) best = { y: height, patch };
    }
    return best;
  }

  /**
   * Highest walkable patch at or below `maxY` within `maxDrop`, used when landing
   * from a jump. Also samples a small foot radius so seams never drop through.
   */
  groundBelow(x: number, maxY: number, z: number, maxDrop = 12): Footing | null {
    const sample = (sx: number, sz: number): Footing | null => {
      let best: Footing | null = null;
      for (const patch of this.patches) {
        const height = heightOn(patch, sx, sz);
        if (height === null) continue;
        if (height > maxY + 0.28 || maxY - height > maxDrop) continue;
        if (!best || height > best.y) best = { y: height, patch };
      }
      return best;
    };
    const center = sample(x, z);
    if (center) return center;
    const r = 0.22;
    let best: Footing | null = null;
    for (const [ox, oz] of [[r, 0], [-r, 0], [0, r], [0, -r]] as const) {
      const hit = sample(x + ox, z + oz);
      if (hit && (!best || hit.y > best.y)) best = hit;
    }
    return best;
  }

  /**
   * Take a step from one place towards another. Returns where the person ends
   * up: the target when it has footing, a smooth bridge across a small seam
   * between platforms, a slide along the edge when only one direction has
   * footing, or null when blocked.
   */
  step(fromX: number, fromY: number, fromZ: number, toX: number, toZ: number, standingOn: Patch | null): { x: number; z: number; footing: Footing } | null {
    const direct = this.footing(toX, fromY, toZ);
    if (direct) return { x: toX, z: toZ, footing: direct };

    // Bridge small gaps (up to GAP_BRIDGE_M) when solid footing continues right ahead.
    const dx = toX - fromX;
    const dz = toZ - fromZ;
    const dist = Math.hypot(dx, dz);
    if (dist > 1e-5) {
      const nx = dx / dist;
      const nz = dz / dist;
      for (const probe of [0.16, 0.32, 0.45, GAP_BRIDGE_M]) {
        const ahead = this.footing(toX + nx * probe, fromY, toZ + nz * probe);
        if (ahead) {
          const blend = Math.min(1, dist / (dist + probe));
          return { x: toX, z: toZ, footing: { y: fromY + (ahead.y - fromY) * blend, patch: ahead.patch } };
        }
      }
    }

    // Slide along the structure the person stands on, so an edge is followed and not stuck to.
    const yaw = standingOn?.frame.yaw ?? 0;
    const cos = Math.cos(yaw);
    const sin = Math.sin(yaw);
    const alongX = dx * cos - dz * sin;
    const alongZ = dx * sin + dz * cos;
    const tries: [number, number][] = [[alongX, 0], [0, alongZ]];
    if (Math.abs(alongZ) > Math.abs(alongX)) tries.reverse();
    for (const [lx, lz] of tries) {
      if (lx === 0 && lz === 0) continue;
      const x = fromX + lx * cos + lz * sin;
      const z = fromZ - lx * sin + lz * cos;
      const footing = this.footing(x, fromY, z);
      if (footing) return { x, z, footing };
    }
    return null;
  }
}
