import {
  BAY_COUNT,
  BAY_ZS,
  buildHallStaticColliders,
  HALL_HALF_X,
  HALL_HALF_Z,
  HALL_HEIGHT,
  LINE_X,
  PLAYER_SPAWN,
  type SolidBoxDef,
} from "../sim/hallLayout";
import type { Vec3 } from "../sim/types";

/**
 * Exact 3D Solid Collision World, Player Capsule Resolver, Camera Spring-Arm
 * Raycaster & Automated Spatial Integrity Auditor.
 *
 * Zero clipping policy: every wall, pillar, machine, conveyor, robot pedestal,
 * sub-agent dock, and showcase plinth has a solid 3D AABB derived directly
 * from `hallLayout.ts`. The walking player uses a circular-footprint capsule
 * with smooth edge sliding; the third-person camera raycasts against every
 * solid collider so it never clips through machines or walls.
 */

export const PLAYER_RADIUS = 0.38;
export const PLAYER_HEIGHT = 1.82;
export const PLAYER_EYE_Y = 1.62;
export const MIN_HEADROOM_M = 2.4;

export interface SpatialOverlap {
  readonly a: string;
  readonly b: string;
  readonly volume: number;
}

export interface SpatialAuditReport {
  readonly colliderCount: number;
  readonly staticOverlaps: readonly SpatialOverlap[];
  readonly spawnClear: boolean;
  readonly aislesPassable: boolean;
  readonly blockedAisles: readonly string[];
}

function clamp(v: number, lo: number, hi: number): number {
  return v < lo ? lo : v > hi ? hi : v;
}

function overlap1D(a0: number, a1: number, b0: number, b1: number): number {
  return Math.max(0, Math.min(a1, b1) - Math.max(a0, b0));
}

/** Ray vs AABB slab intersection; returns hit fraction `t in [0, 1]` or null. */
function rayBoxHit(origin: Readonly<Vec3>, dir: Readonly<Vec3>, box: SolidBoxDef): number | null {
  let tMin = 0;
  let tMax = 1;

  const axes: readonly [number, number, number, number][] = [
    [origin.x, dir.x, box.minX, box.maxX],
    [origin.y, dir.y, box.minY, box.maxY],
    [origin.z, dir.z, box.minZ, box.maxZ],
  ];

  for (const [o, d, bMin, bMax] of axes) {
    if (Math.abs(d) < 1e-8) {
      if (o < bMin || o > bMax) return null;
      continue;
    }
    const inv = 1 / d;
    let t1 = (bMin - o) * inv;
    let t2 = (bMax - o) * inv;
    if (t1 > t2) {
      const tmp = t1;
      t1 = t2;
      t2 = tmp;
    }
    tMin = Math.max(tMin, t1);
    tMax = Math.min(tMax, t2);
    if (tMin > tMax) return null;
  }
  return tMin >= 0 && tMin <= 1 ? tMin : null;
}

export class CollisionWorld {
  readonly colliders: readonly SolidBoxDef[];
  /** Dynamic cylinder obstacles (e.g. moving AGVs & deployed sub-agent robots). */
  private readonly dynamicCylinders: { id: string; x: number; z: number; radius: number; maxY: number }[] = [];

  constructor(colliders: readonly SolidBoxDef[] = buildHallStaticColliders()) {
    this.colliders = colliders;
  }

  /** Replace dynamic obstacle cylinders for the current frame. */
  setDynamicObstacles(
    obstacles: readonly { id: string; x: number; z: number; radius: number; maxY: number }[],
  ): void {
    this.dynamicCylinders.length = 0;
    for (const obs of obstacles) this.dynamicCylinders.push(obs);
  }

  /**
   * Resolve a 2D horizontal capsule footprint `(x, z, radius)` at elevation `feetY`
   * against every static solid collider and dynamic robot/AGV obstacle.
   * Iterates 4 passes for clean multi-corner sliding with zero penetration.
   */
  resolveCapsule(
    x: number,
    feetY: number,
    z: number,
    radius = PLAYER_RADIUS,
    height = PLAYER_HEIGHT,
  ): { x: number; z: number; hit: boolean } {
    let rx = clamp(x, -HALL_HALF_X + radius + 0.02, HALL_HALF_X - radius - 0.02);
    let rz = clamp(z, -HALL_HALF_Z + radius + 0.02, HALL_HALF_Z - radius - 0.02);
    let hit = rx !== x || rz !== z;
    const headY = feetY + height;

    for (let iter = 0; iter < 4; iter += 1) {
      let pushed = false;
      for (const box of this.colliders) {
        if (headY <= box.minY + 0.02 || feetY >= box.maxY - 0.02) continue;
        const cx = clamp(rx, box.minX, box.maxX);
        const cz = clamp(rz, box.minZ, box.maxZ);
        const dx = rx - cx;
        const dz = rz - cz;
        const distSq = dx * dx + dz * dz;
        if (distSq >= radius * radius) continue;

        pushed = true;
        hit = true;
        if (distSq > 1e-9) {
          const dist = Math.sqrt(distSq);
          const push = radius - dist + 0.001;
          rx += (dx / dist) * push;
          rz += (dz / dist) * push;
        } else {
          // Inside AABB: eject along shortest face normal.
          const penLeft = Math.abs(rx - box.minX);
          const penRight = Math.abs(box.maxX - rx);
          const penBack = Math.abs(rz - box.minZ);
          const penFront = Math.abs(box.maxZ - rz);
          const m = Math.min(penLeft, penRight, penBack, penFront);
          if (m === penLeft) rx = box.minX - radius - 0.001;
          else if (m === penRight) rx = box.maxX + radius + 0.001;
          else if (m === penBack) rz = box.minZ - radius - 0.001;
          else rz = box.maxZ + radius + 0.001;
        }
      }

      for (const cyl of this.dynamicCylinders) {
        if (feetY >= cyl.maxY - 0.02) continue;
        const dx = rx - cyl.x;
        const dz = rz - cyl.z;
        const minDist = radius + cyl.radius;
        const distSq = dx * dx + dz * dz;
        if (distSq >= minDist * minDist) continue;
        pushed = true;
        hit = true;
        const dist = Math.sqrt(Math.max(distSq, 1e-8));
        const push = minDist - dist + 0.001;
        rx += (dx / dist) * push;
        rz += (dz / dist) * push;
      }

      rx = clamp(rx, -HALL_HALF_X + radius + 0.02, HALL_HALF_X - radius - 0.02);
      rz = clamp(rz, -HALL_HALF_Z + radius + 0.02, HALL_HALF_Z - radius - 0.02);
      if (!pushed) break;
    }

    return { x: rx, z: rz, hit };
  }

  /** Returns true when a capsule centered at `(x, feetY, z)` has zero overlap. */
  isClear(
    x: number,
    feetY: number,
    z: number,
    radius = PLAYER_RADIUS,
    height = PLAYER_HEIGHT,
    staticOnly = false,
  ): boolean {
    if (x - radius < -HALL_HALF_X || x + radius > HALL_HALF_X || z - radius < -HALL_HALF_Z || z + radius > HALL_HALF_Z) {
      return false;
    }
    const maxY = feetY + height;
    for (const box of this.colliders) {
      if (maxY <= box.minY || feetY >= box.maxY) continue;
      const cx = clamp(x, box.minX, box.maxX);
      const cz = clamp(z, box.minZ, box.maxZ);
      const dx = x - cx;
      const dz = z - cz;
      if (dx * dx + dz * dz < radius * radius) return false;
    }
    if (!staticOnly) {
      for (const dyn of this.dynamicCylinders) {
        if (feetY >= dyn.maxY) continue;
        const minDist = radius + dyn.radius;
        const dx = x - dyn.x;
        const dz = z - dyn.z;
        if (dx * dx + dz * dz < minDist * minDist) return false;
      }
    }
    return true;
  }

  /**
   * Spring-arm camera raycast: pulls `desired` closer to `anchor` with a safety
   * margin whenever any wall, pillar, or tall machine lies between them.
   */
  clipCameraRay(anchor: Readonly<Vec3>, desired: Readonly<Vec3>, margin = 0.28): Vec3 {
    const dir: Vec3 = {
      x: desired.x - anchor.x,
      y: desired.y - anchor.y,
      z: desired.z - anchor.z,
    };
    const len = Math.hypot(dir.x, dir.y, dir.z);
    if (len < 1e-5) return { ...desired };

    let bestT = 1.0;
    for (const box of this.colliders) {
      const hitT = rayBoxHit(anchor, dir, box);
      if (hitT !== null && hitT < bestT) bestT = hitT;
    }

    const safeT = bestT < 1.0 ? Math.max(0.15, bestT - margin / len) : 1.0;
    return {
      x: clamp(anchor.x + dir.x * safeT, -HALL_HALF_X + margin, HALL_HALF_X - margin),
      y: clamp(anchor.y + dir.y * safeT, 0.35, HALL_HEIGHT - 0.5),
      z: clamp(anchor.z + dir.z * safeT, -HALL_HALF_Z + margin, HALL_HALF_Z - margin),
    };
  }

  /**
   * Automated 3D spatial integrity verification (real anti-AI-slop CI gate):
   * - Verifies 0 overlapping static solid colliders
   * - Verifies player spawn is unobstructed
   * - Verifies every longitudinal walkway aisle and cross-corridor is passable
   *   end-to-end with full capsule radius and >= 2.4 m vertical headroom.
   */
  auditSpatialIntegrity(): SpatialAuditReport {
    const staticOverlaps: SpatialOverlap[] = [];
    for (let i = 0; i < this.colliders.length; i += 1) {
      const a = this.colliders[i];
      for (let j = i + 1; j < this.colliders.length; j += 1) {
        const b = this.colliders[j];
        const ox = overlap1D(a.minX, a.maxX, b.minX, b.maxX);
        if (ox <= 1e-4) continue;
        const oy = overlap1D(a.minY, a.maxY, b.minY, b.maxY);
        if (oy <= 1e-4) continue;
        const oz = overlap1D(a.minZ, a.maxZ, b.minZ, b.maxZ);
        if (oz <= 1e-4) continue;
        staticOverlaps.push({ a: a.id, b: b.id, volume: ox * oy * oz });
      }
    }

    const spawnClear = this.isClear(PLAYER_SPAWN.x, PLAYER_SPAWN.y, PLAYER_SPAWN.z, PLAYER_RADIUS, MIN_HEADROOM_M, true);

    const blockedAisles: string[] = [];
    const aisleZs: readonly [string, number][] = [
      ["south_promenade", 13.8],
      ["aisle_mid_south", (BAY_ZS[1] + BAY_ZS[2]) * 0.5],
      ["aisle_mid_north", (BAY_ZS[0] + BAY_ZS[1]) * 0.5],
      ["north_corridor", -13.0],
    ];
    for (const [name, z] of aisleZs) {
      for (let x = -22.5; x <= 26.0; x += 0.5) {
        if (!this.isClear(x, 0, z, PLAYER_RADIUS, MIN_HEADROOM_M, true)) {
          blockedAisles.push(`${name}@x=${x.toFixed(1)}`);
          break;
        }
      }
    }

    const crossXs: readonly [string, number][] = [
      ["west_corridor", -22.0],
      ["agv_boulevard", LINE_X.agvLaneCenter],
      ["east_walkway", 26.2],
    ];
    for (const [name, x] of crossXs) {
      for (let z = -13.5; z <= 14.5; z += 0.5) {
        if (!this.isClear(x, 0, z, PLAYER_RADIUS, MIN_HEADROOM_M, true)) {
          blockedAisles.push(`${name}@z=${z.toFixed(1)}`);
          break;
        }
      }
    }

    // Verify showcase pedestals have walkable access at all 3 bays.
    for (let bay = 0; bay < BAY_COUNT; bay += 1) {
      const z0 = BAY_ZS[bay];
      if (!this.isClear(LINE_X.showcaseCenter + 2.4, 0, z0, PLAYER_RADIUS, MIN_HEADROOM_M, true)) {
        blockedAisles.push(`showcase_access_bay${bay}`);
      }
    }

    return {
      colliderCount: this.colliders.length,
      staticOverlaps,
      spawnClear,
      aislesPassable: blockedAisles.length === 0,
      blockedAisles,
    };
  }
}
