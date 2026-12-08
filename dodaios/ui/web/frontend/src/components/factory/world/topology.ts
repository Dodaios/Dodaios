import { CatmullRomCurve3, Vector3 } from "three";

import {
  SPECIALIST_WORKSHOP_IDS,
  WORKSHOP_IDS,
  type SpecialistWorkshopId,
  type WorkshopId,
} from "../data/workshopRouter";

/**
 * Master 10-Workshop Spatial Topology, Staggered Elevations, 4-Trunk
 * Convergence Viaduct Splines, Outer Works Tram Loop & 20 Audit Camera Presets.
 *
 * Right-handed Three.js Y-up coordinate system centered on W10 at `(0, 0, 0)`.
 * Every specialist workshop's local `+X` faces radially inward toward `(0, 0, 0)`
 * under Three.js `Object3D.rotation.y = site.yaw`, matching `world/walk.ts`.
 */

export type TrunkIndex = 0 | 1 | 2 | 3;

export interface WorkshopSite {
  id: WorkshopId;
  index: number;
  angleDeg: number;
  angleRad: number;
  radius: number;
  x: number;
  y: number;
  z: number;
  yaw: number;
  trunkIndex: TrunkIndex;
  deckWidth: number;
  deckDepth: number;
  accentHex: string;
}

export interface CameraPreset {
  position: [number, number, number];
  target: [number, number, number];
  fov?: number;
}

export type AuditCameraPresetId =
  | WorkshopId
  | "overview_high"
  | "overview_low"
  | "tram_vista_a"
  | "tram_vista_b"
  | "catwalk_hub"
  | "catwalk_north"
  | "convergence_ne"
  | "convergence_sw"
  | "approval_console"
  | "follow_deliverable";

export const HUB_RADIUS = 13.5;
export const HUB_WALKWAY_INNER = 14.0;
export const HUB_WALKWAY_OUTER = 17.0;
export const HUB_DOCK_RADIUS = 12.8;
export const HUB_DOCK_Y = 0.25;
export const TRAM_LOOP_RADIUS = 59.0;
export const SHAFT_WALL_RADIUS = 86.0;
export const SPECIALIST_DECK_WIDTH = 15.0;
export const SPECIALIST_DECK_DEPTH = 16.0;
export const WORKSHOP_EXIT_LOCAL: readonly [number, number, number] = [7.5, 0.35, 0];

/** Cardinal-diagonal radial docking trunk angles (NE, SE, SW, NW) in degrees. */
export const TRUNK_ANGLES_DEG: readonly [number, number, number, number] = [45, 135, 225, 315];

const DEG_TO_RAD = Math.PI / 180;

interface SiteSeed {
  id: WorkshopId;
  index: number;
  angleDeg: number;
  radius: number;
  y: number;
  trunkIndex: TrunkIndex;
  deckWidth: number;
  deckDepth: number;
  accentHex: string;
}

const SITE_SEEDS: readonly SiteSeed[] = [
  { id: "w01", index: 0, angleDeg: 20, radius: 44, y: 6.0, trunkIndex: 0, deckWidth: SPECIALIST_DECK_WIDTH, deckDepth: SPECIALIST_DECK_DEPTH, accentHex: "#ff7a22" },
  { id: "w02", index: 1, angleDeg: 60, radius: 45, y: 8.5, trunkIndex: 0, deckWidth: SPECIALIST_DECK_WIDTH, deckDepth: SPECIALIST_DECK_DEPTH, accentHex: "#e8a838" },
  { id: "w03", index: 2, angleDeg: 100, radius: 44, y: 5.0, trunkIndex: 1, deckWidth: SPECIALIST_DECK_WIDTH, deckDepth: SPECIALIST_DECK_DEPTH, accentHex: "#36c6bb" },
  { id: "w04", index: 3, angleDeg: 140, radius: 46, y: 9.0, trunkIndex: 1, deckWidth: SPECIALIST_DECK_WIDTH, deckDepth: SPECIALIST_DECK_DEPTH, accentHex: "#22d4c2" },
  { id: "w05", index: 4, angleDeg: 180, radius: 44, y: 4.5, trunkIndex: 1, deckWidth: SPECIALIST_DECK_WIDTH, deckDepth: SPECIALIST_DECK_DEPTH, accentHex: "#d9824c" },
  { id: "w06", index: 5, angleDeg: 220, radius: 45, y: 7.5, trunkIndex: 2, deckWidth: SPECIALIST_DECK_WIDTH, deckDepth: SPECIALIST_DECK_DEPTH, accentHex: "#e5dcc8" },
  { id: "w07", index: 6, angleDeg: 260, radius: 46, y: 10.0, trunkIndex: 2, deckWidth: SPECIALIST_DECK_WIDTH, deckDepth: SPECIALIST_DECK_DEPTH, accentHex: "#ffcf5c" },
  { id: "w08", index: 7, angleDeg: 300, radius: 44, y: 6.5, trunkIndex: 3, deckWidth: SPECIALIST_DECK_WIDTH, deckDepth: SPECIALIST_DECK_DEPTH, accentHex: "#4fa896" },
  { id: "w09", index: 8, angleDeg: 340, radius: 45, y: 8.0, trunkIndex: 3, deckWidth: SPECIALIST_DECK_WIDTH, deckDepth: SPECIALIST_DECK_DEPTH, accentHex: "#62b56e" },
  { id: "w10", index: 9, angleDeg: 0, radius: 0, y: 0.0, trunkIndex: 0, deckWidth: HUB_WALKWAY_OUTER * 2, deckDepth: HUB_WALKWAY_OUTER * 2, accentHex: "#22c7b8" },
];

function createSite(seed: SiteSeed): WorkshopSite {
  const angleRad = seed.angleDeg * DEG_TO_RAD;
  const x = seed.radius > 0 ? Math.cos(angleRad) * seed.radius : 0;
  const z = seed.radius > 0 ? Math.sin(angleRad) * seed.radius : 0;
  // In Three.js Y-up, rotating local +X by `yaw` gives `(cos yaw, 0, -sin yaw)`.
  // Choosing `atan2(z, -x)` maps local +X exactly to `(-x/r, 0, -z/r)` (radially inward).
  const yaw = seed.radius > 0 ? Math.atan2(z, -x) : 0;
  return {
    id: seed.id,
    index: seed.index,
    angleDeg: seed.angleDeg,
    angleRad,
    radius: seed.radius,
    x,
    y: seed.y,
    z,
    yaw,
    trunkIndex: seed.trunkIndex,
    deckWidth: seed.deckWidth,
    deckDepth: seed.deckDepth,
    accentHex: seed.accentHex,
  };
}

export const WORKSHOP_SITE_LIST: readonly WorkshopSite[] = SITE_SEEDS.map(createSite);

export const WORKSHOP_SITES: Record<WorkshopId, WorkshopSite> = WORKSHOP_SITE_LIST.reduce(
  (acc, site) => {
    acc[site.id] = site;
    return acc;
  },
  {} as Record<WorkshopId, WorkshopSite>,
);

export const SPECIALIST_SITES: readonly WorkshopSite[] = SPECIALIST_WORKSHOP_IDS.map(
  (id) => WORKSHOP_SITES[id],
);

export function getWorkshopSite(id: WorkshopId): WorkshopSite {
  return WORKSHOP_SITES[id];
}

/** Transforms a workshop-local point `(lx, ly, lz)` into world coordinates. */
export function siteToWorld(site: WorkshopSite, lx: number, ly: number, lz: number): Vector3 {
  const cos = Math.cos(site.yaw);
  const sin = Math.sin(site.yaw);
  return new Vector3(
    site.x + lx * cos + lz * sin,
    site.y + ly,
    site.z - lx * sin + lz * cos,
  );
}

/** Returns the world-space docking apron coordinate on W10 for a convergence trunk. */
export function trunkDockPoint(trunkIndex: TrunkIndex, radius = HUB_DOCK_RADIUS, y = HUB_DOCK_Y): Vector3 {
  const angleRad = TRUNK_ANGLES_DEG[trunkIndex] * DEG_TO_RAD;
  return new Vector3(Math.cos(angleRad) * radius, y, Math.sin(angleRad) * radius);
}

function shortestAngleDelta(fromRad: number, toRad: number): number {
  let delta = (toRad - fromRad) % (Math.PI * 2);
  if (delta > Math.PI) delta -= Math.PI * 2;
  if (delta < -Math.PI) delta += Math.PI * 2;
  return delta;
}

function smoothstep(t: number): number {
  const c = Math.max(0, Math.min(1, t));
  return c * c * (3 - 2 * c);
}

/** Half the radial span of a specialist workshop deck; its bridge leaves from the inner edge. */
export const WORKSHOP_DECK_HALF_X = 9.0;
/** Inner and outer edge of the hub's ring walkway. */
export const RING_INNER_R = 13.8;
export const RING_OUTER_R = 17.2;
/**
 * Each rail trunk crosses the ring walkway at grade, between these radii: a level crossing
 * with a flush plate, where sleds give way to a person on the rails.
 */
export const LEVEL_CROSSING_INNER_R = RING_INNER_R - 0.2;
export const LEVEL_CROSSING_OUTER_R = RING_OUTER_R + 0.3;
export const LEVEL_CROSSING_HALF_W = 1.7;
/** Radius where a bridge comes down on the ring, unless the walkway reaches further out. */
export const BRIDGE_LAND_R = 16.5;
/** A bridge runs this far to the side of its deck's centre line, on the side of its trunk. */
export const BRIDGE_OFFSET_Z = 3.5;
export const BRIDGE_HALF_W = 1.05;
/** The south transfer station: a tram stop with its own bridge down to the overlook. */
export const SOUTH_TRANSFER_DEG = 200;
export const SOUTH_TRANSFER_R = 54.4;
export const SOUTH_TRANSFER_Y = 3.0;
export const SOUTH_TRANSFER_BRIDGE_Z = 2.6;
export const SOUTH_TRANSFER_BRIDGE_X = 1.8;

/**
 * Clearances where a rail crosses a walk bridge. A loaded sled stands this high over
 * the rail top; the viaduct reaches this far below it (`rail_viaduct.glb`); a bridge's
 * structure hangs this far under its walking surface; a person needs this much headroom.
 */
export const SLED_HEIGHT_M = 4.0;
export const VIADUCT_DEPTH_M = 1.46;
export const BRIDGE_DEPTH_M = 1.0;
export const HEADROOM_M = 2.3;
/** Half the width a loaded sled sweeps, plus a hand's breadth. */
const SLED_HALF_W_M = 1.9;

interface LocalFrame { x: number; y: number; z: number; yaw: number }

function frameToWorld(frame: LocalFrame, lx: number, ly: number, lz: number): Vector3 {
  const cos = Math.cos(frame.yaw);
  const sin = Math.sin(frame.yaw);
  return new Vector3(frame.x + lx * cos + lz * sin, frame.y + ly, frame.z - lx * sin + lz * cos);
}

/**
 * Which side of its deck a workshop's bridge runs on: away from its trunk, as its rail
 * turns towards the trunk, so the walkway and the rail leave the deck on opposite sides.
 */
export function bridgeLateralZ(site: WorkshopSite): number {
  const delta = shortestAngleDelta(site.angleRad, TRUNK_ANGLES_DEG[site.trunkIndex] * DEG_TO_RAD);
  return delta >= 0 ? BRIDGE_OFFSET_Z : -BRIDGE_OFFSET_Z;
}

/** The hub walkway's outer edge at an angle: the ring, widened into the south overlook. */
export function ringOuterR(ang: number): number {
  const span = 24 * DEG_TO_RAD;
  const d = Math.abs(shortestAngleDelta(ang, Math.PI * 0.5));
  return d >= span ? RING_OUTER_R : RING_OUTER_R + (19.6 - RING_OUTER_R) * Math.cos((d / span) * Math.PI * 0.5) ** 2;
}

/**
 * Where a bridge from a deck at `radius` (lateral offset `bz`) comes down on the hub, in the
 * deck's local X: just inside the walkway's outer edge, so the stair ends on the walkway and
 * never runs on across it (the overlook reaches further out than the ring).
 */
export function bridgeLandX(frame: LocalFrame, radius: number, bz: number): number {
  let landR = BRIDGE_LAND_R;
  let x = radius - Math.sqrt(landR * landR - bz * bz);
  for (let i = 0; i < 3; i += 1) {
    const p = frameToWorld(frame, x, -frame.y, bz);
    landR = Math.max(BRIDGE_LAND_R, ringOuterR(Math.atan2(p.z, p.x)) - 0.7);
    x = radius - Math.sqrt(landR * landR - bz * bz);
  }
  return x;
}

export function southTransferFrame(): LocalFrame {
  const rad = SOUTH_TRANSFER_DEG * DEG_TO_RAD;
  return {
    x: Math.cos(rad) * SOUTH_TRANSFER_R, y: SOUTH_TRANSFER_Y, z: Math.sin(rad) * SOUTH_TRANSFER_R,
    yaw: Math.atan2(Math.sin(rad), -Math.cos(rad)),
  };
}

/** A walk bridge's centre line on its walking surface, from the top to where it lands. */
export interface WalkBridgeLine {
  from: Vector3;
  to: Vector3;
}

let bridgeLinesCache: WalkBridgeLine[] | null = null;

/** Every bridge a person walks down to the hub: one per specialist deck and the south transfer. */
export function walkBridgeLines(): readonly WalkBridgeLine[] {
  if (bridgeLinesCache) return bridgeLinesCache;
  const lines: WalkBridgeLine[] = [];
  for (const site of SPECIALIST_SITES) {
    const bz = bridgeLateralZ(site);
    const endX = bridgeLandX(site, site.radius, bz);
    lines.push({ from: siteToWorld(site, WORKSHOP_DECK_HALF_X, 0, bz), to: siteToWorld(site, endX, -site.y, bz) });
  }
  const south = southTransferFrame();
  const southEnd = bridgeLandX(south, SOUTH_TRANSFER_R, SOUTH_TRANSFER_BRIDGE_Z);
  lines.push({
    from: frameToWorld(south, SOUTH_TRANSFER_BRIDGE_X, 0, SOUTH_TRANSFER_BRIDGE_Z),
    to: frameToWorld(south, southEnd, -SOUTH_TRANSFER_Y, SOUTH_TRANSFER_BRIDGE_Z),
  });
  bridgeLinesCache = lines;
  return lines;
}

/**
 * Whether a point lies under (or on) a walkway: a bridge or the hub ring, widened by `pad`.
 * Returns the walking height there, or null. A pier standing here would block the way.
 */
export function walkwayAbove(x: number, z: number, pad: number): number | null {
  const r = Math.hypot(x, z);
  if (r >= RING_INNER_R - pad && r <= ringOuterR(Math.atan2(z, x)) + pad) return 0;
  for (const line of walkBridgeLines()) {
    const dx = line.to.x - line.from.x;
    const dz = line.to.z - line.from.z;
    const len2 = dx * dx + dz * dz;
    const s = Math.max(0, Math.min(1, ((x - line.from.x) * dx + (z - line.from.z) * dz) / len2));
    const px = line.from.x + dx * s;
    const pz = line.from.z + dz * s;
    if (Math.hypot(x - px, z - pz) <= BRIDGE_HALF_W + pad) return line.from.y + (line.to.y - line.from.y) * s;
  }
  return null;
}

/** Spacing of the samples a rail's height profile is worked out on. */
const PROFILE_STEP_M = 0.5;
/** Steepest a rail may climb or fall (rise over run). */
export const RAIL_MAX_GRADE = 0.32;
/** The rail's first and last metres keep their height: the exit bay and the level crossing. */
const PINNED_START_M = 2;
const PINNED_HUB_R = LEVEL_CROSSING_OUTER_R + 1.5;

interface ProfileSample { x: number; z: number; d: number; y: number; pinned: boolean }
/** Heights a rail must stay out of at one sample: (under, over) for one bridge above or below. */
interface Band { i: number; bridge: number; under: number; over: number }

/**
 * Routes a rail so it never runs through a walk bridge, keeping its course in plan. Wherever
 * a loaded sled's width passes over or under a bridge, the rail must either clear the walker's
 * head with its whole viaduct, or pass below the bridge with a loaded sled's height to spare.
 * For each bridge it takes the side that needs the smaller change, and eases into it no
 * steeper than `RAIL_MAX_GRADE`, never touching the exit bay or the level crossing at the hub.
 */
export function clearOfWalkBridges(points: Vector3[]): Vector3[] {
  const base = new CatmullRomCurve3(points, false, "centripetal", 0.5);
  const length = base.getLength();
  const n = Math.max(2, Math.ceil(length / PROFILE_STEP_M));
  const samples: ProfileSample[] = base.getSpacedPoints(n).map((p, i) => {
    const d = (i / n) * length;
    return { x: p.x, z: p.z, d, y: p.y, pinned: d < PINNED_START_M || Math.hypot(p.x, p.z) < PINNED_HUB_R };
  });
  const lines = walkBridgeLines();
  const reach = BRIDGE_HALF_W + SLED_HALF_W_M;
  const bands: Band[] = [];
  samples.forEach((s, i) => {
    lines.forEach((line, bridge) => {
      const dx = line.to.x - line.from.x;
      const dz = line.to.z - line.from.z;
      const t = ((s.x - line.from.x) * dx + (s.z - line.from.z) * dz) / (dx * dx + dz * dz);
      if (t < 0 || t > 1) return;
      if (Math.hypot(s.x - (line.from.x + dx * t), s.z - (line.from.z + dz * t)) > reach) return;
      const walkY = line.from.y + (line.to.y - line.from.y) * t;
      bands.push({ i, bridge, under: walkY - BRIDGE_DEPTH_M - SLED_HEIGHT_M, over: walkY + HEADROOM_M + VIADUCT_DEPTH_M });
    });
  });


  const clear = (ys: number[], band: Band): boolean => ys[band.i] <= band.under + 1e-6 || ys[band.i] >= band.over - 1e-6;
  let ys = samples.map((s) => s.y);
  for (const bridge of [...new Set(bands.map((b) => b.bridge))]) {
    const mine = bands.filter((b) => b.bridge === bridge);
    if (mine.every((b) => clear(ys, b))) continue;
    const shaped = (side: "over" | "under"): number[] | null => {
      const next = ys.slice();
      for (let j = 0; j < samples.length; j += 1) {
        for (const b of mine) {
          const slack = RAIL_MAX_GRADE * Math.abs(samples[j].d - samples[b.i].d);
          next[j] = side === "over" ? Math.max(next[j], b.over + 0.3 - slack) : Math.min(next[j], b.under - 0.3 + slack);
        }
      }
      const pinnedKept = samples.every((s, j) => !s.pinned || Math.abs(next[j] - ys[j]) < 1e-6);
      const othersKept = bands.every((b) => b.bridge === bridge || !clear(ys, b) || clear(next, b));
      return pinnedKept && othersKept ? next : null;
    };
    const cost = (candidate: number[] | null): number =>
      candidate ? candidate.reduce((sum, y, j) => sum + Math.abs(y - ys[j]), 0) : Infinity;
    const over = shaped("over");
    const under = shaped("under");
    const pick = cost(over) <= cost(under) ? over : under;
    if (pick) ys = pick;
  }
  // Ease every stretch steeper than a rail can run by spreading it over its neighbours,
  // as long as no bridge loses its clearance.
  const step = length / n;
  const bandsAt = samples.map(() => [] as Band[]);
  for (const band of bands) bandsAt[band.i].push(band);
  for (let pass = 0; pass < 4000; pass += 1) {
    let eased = false;
    for (let j = 1; j < samples.length - 1; j += 1) {
      if (samples[j].pinned) continue;
      const steep = Math.max(Math.abs(ys[j] - ys[j - 1]), Math.abs(ys[j + 1] - ys[j])) > RAIL_MAX_GRADE * step;
      if (!steep) continue;
      const before = ys[j];
      ys[j] = (ys[j - 1] + ys[j + 1]) * 0.5;
      if (bandsAt[j].some((b) => !clear(ys, b))) ys[j] = before;
      else eased = eased || Math.abs(ys[j] - before) > 1e-4;
    }
    if (!eased) break;
  }
  // Rebuild the course through the profile: a point every two metres, and the ends exactly.
  const every = Math.max(1, Math.round(2 / PROFILE_STEP_M));
  const out: Vector3[] = [];
  for (let j = 0; j < samples.length; j += every) out.push(new Vector3(samples[j].x, ys[j], samples[j].z));
  const last = points[points.length - 1];
  if (out[out.length - 1].distanceTo(last) > 0.5) out.push(last.clone());
  else out[out.length - 1] = last.clone();
  out[0] = points[0].clone();
  return out;
}

/**
 * Generates a smooth elevated iron viaduct rail spline from a specialist
 * workshop's inner output bay `local (7.5, 0.35, 0)` sloping smoothly down
 * and converging onto its assigned radial W10 docking apron (`R = 12.8, Y = 0.25`).
 */
export function buildViaductCurve(id: SpecialistWorkshopId): CatmullRomCurve3 {
  const site = WORKSHOP_SITES[id];
  const [exitX, exitY, exitZ] = WORKSHOP_EXIT_LOCAL;
  const start = siteToWorld(site, exitX, exitY, exitZ);
  const exitLead = siteToWorld(site, exitX + 4.0, exitY - 0.05, exitZ);

  const trunkAngleRad = TRUNK_ANGLES_DEG[site.trunkIndex] * DEG_TO_RAD;
  const angleDelta = shortestAngleDelta(site.angleRad, trunkAngleRad);
  const startRadius = Math.hypot(start.x, start.z);
  const startY = start.y;

  const samplePolar = (uAngle: number, radius: number, uDrop: number): Vector3 => {
    const theta = site.angleRad + angleDelta * uAngle;
    const y = startY + (HUB_DOCK_Y - startY) * smoothstep(uDrop);
    return new Vector3(Math.cos(theta) * radius, y, Math.sin(theta) * radius);
  };

  const midUpper = samplePolar(0.6, startRadius * 0.85, 0.3);
  const midLower = samplePolar(0.92, 25.0, 0.68);
  // The last stretch runs straight in along the trunk, so the track crosses the hub walkway
  // at right angles over its level crossing, instead of sweeping across it.
  const trunkEntry = new Vector3(
    Math.cos(trunkAngleRad) * 20.5,
    HUB_DOCK_Y + (startY - HUB_DOCK_Y) * 0.14,
    Math.sin(trunkAngleRad) * 20.5,
  );
  const trunkApproach = new Vector3(
    Math.cos(trunkAngleRad) * 17.5,
    HUB_DOCK_Y,
    Math.sin(trunkAngleRad) * 17.5,
  );
  const dock = trunkDockPoint(site.trunkIndex, HUB_DOCK_RADIUS, HUB_DOCK_Y);

  return new CatmullRomCurve3(
    clearOfWalkBridges([start, exitLead, midUpper, midLower, trunkEntry, trunkApproach, dock]),
    false,
    "centripetal",
    0.5,
  );
}

/**
 * Generates the closed elevated undulating circular-spiral viaduct around
 * `R = 59 m` passing cleanly by all 9 specialist workshop tram platforms
 * (`Y = site.y`) plus a dramatic overlook dip near the South bridge (`200 deg`).
 */
export function buildTramLoopCurve(): CatmullRomCurve3 {
  const points: Vector3[] = [];
  const count = SPECIALIST_SITES.length;

  for (let i = 0; i < count; i += 1) {
    const current = SPECIALIST_SITES[i];
    const next = SPECIALIST_SITES[(i + 1) % count];

    points.push(
      new Vector3(
        Math.cos(current.angleRad) * TRAM_LOOP_RADIUS,
        current.y,
        Math.sin(current.angleRad) * TRAM_LOOP_RADIUS,
      ),
    );

    const midDeg = (current.angleDeg + 20) % 360;
    const midRad = midDeg * DEG_TO_RAD;
    // Dramatic overlook dip near the South bridge (200 deg, between W05 and W06).
    const isSouthOverlook = midDeg === 200;
    const midRadius = isSouthOverlook ? TRAM_LOOP_RADIUS - 1.5 : TRAM_LOOP_RADIUS + 0.4;
    const midY = isSouthOverlook ? 3.0 : (current.y + next.y) * 0.5;
    points.push(new Vector3(Math.cos(midRad) * midRadius, midY, Math.sin(midRad) * midRadius));
  }

  return new CatmullRomCurve3(points, true, "centripetal", 0.5);
}

function roundTuple(v: Vector3): [number, number, number] {
  return [
    Math.round(v.x * 100) / 100,
    Math.round(v.y * 100) / 100,
    Math.round(v.z * 100) / 100,
  ];
}

function localHeroPreset(
  id: SpecialistWorkshopId,
  posLocal: readonly [number, number, number],
  targetLocal: readonly [number, number, number],
  fov: number,
): CameraPreset {
  const site = WORKSHOP_SITES[id];
  const pos = siteToWorld(site, posLocal[0], posLocal[1], posLocal[2]);
  const target = siteToWorld(site, targetLocal[0], targetLocal[1], targetLocal[2]);
  return { position: roundTuple(pos), target: roundTuple(target), fov };
}

/** 20 fixed heroic audit camera angles covering all 10 workshops and 10 macro/vista frames. */
export const AUDIT_CAMERA_PRESETS: Record<AuditCameraPresetId, CameraPreset> = {
  // W01: tight 3/4 diagonal on open clamshell mold, suspended '{' brace & roller conveyor
  w01: localHeroPreset("w01", [-3.4, 3.65, 5.6], [0.25, 1.95, -0.15], 44),
  // W02: tight diagonal macro across the 3 tilted brass chase rails, gripper arm & Linotype press
  w02: localHeroPreset("w02", [-3.6, 4.3, -3.9], [0.55, 1.65, -0.05], 44),
  // W03: tight 3/4 view onto machined App UI tablet chassis, amber keys & 4-suction-cup glass gantry
  w03: localHeroPreset("w03", [-4.6, 3.75, 4.4], [0.15, 2.05, -0.15], 43),
  // W04: dramatic low-3/4 diagonal along emerald glass bar prisms + copper trend wire, crucibles left
  w04: localHeroPreset("w04", [-3.4, 3.6, 6.2], [0.2, 1.8, -0.2], 44),
  // W05: dramatic 3/4 diagonal along sculpted copper waveform, twin rollers left, inspection deck right
  w05: localHeroPreset("w05", [-3.6, 4.1, 7.4], [0.35, 1.55, 0.45], 44),
  // W06: tighter diagonal framing putting Muse head + hoppers upper-left & 72x48 sunset mosaic bed + brass roller filling frame
  w06: localHeroPreset("w06", [-2.55, 5.45, 7.05], [0.32, 2.95, 0.18], 45),
  // W07: close-up along sweeping backlit perforated 4-bird celluloid filmstrip into spoked copper reel
  w07: localHeroPreset("w07", [-2.6, 2.85, 6.8], [0.55, 2.45, -0.15], 45),
  // W08: tighter rotated front-3/4 stag portrait keeping full antlers inside top margin at heroic scale
  w08: localHeroPreset("w08", [-7.35, 4.85, -1.55], [0.05, 4.10, 0.35], 44),
  // W09: full 3/4 framing brass 4-prong claw gantry + insulators, stone-bridge waterfall diorama & outgoing rail bridge
  w09: localHeroPreset("w09", [-6.35, 6.25, 11.35], [0.55, 3.65, 0.7], 47),
  // W10: elevated 3/4 hub vista looking cleanly into crystal-clear Product Cube, rotary ring, 3 cranes & 4 trunks
  w10: { position: [23.8, 14.6, 7.4], target: [0, 1.9, 0], fov: 46 },
  overview_high: { position: [54.0, 56.0, 48.0], target: [0, 3.5, 0], fov: 50 },
  overview_low: { position: [46.0, 1.5, 42.0], target: [0, -4.0, 0], fov: 52 },
  tram_vista_a: { position: [45.2, 10.2, 37.9], target: [4.0, 4.0, 2.0], fov: 50 },
  tram_vista_b: { position: [-55.0, 6.2, -20.0], target: [0, 4.5, 0], fov: 50 },
  catwalk_hub: { position: [0.0, 2.25, 13.3], target: [0.0, 2.55, 0.0], fov: 48 },
  catwalk_north: { position: [24.1, 5.2, 9.7], target: [-4.0, 3.2, -2.0], fov: 50 },
  convergence_ne: { position: [18.0, 8.5, -18.0], target: [6.0, 2.0, -6.0], fov: 46 },
  convergence_sw: { position: [-18.0, 8.5, 18.0], target: [-6.0, 2.0, 6.0], fov: 46 },
  approval_console: { position: [4.6, 2.9, 19.4], target: [0.0, 2.1, 14.4], fov: 46 },
  follow_deliverable: { position: [14.5, 8.6, -13.2], target: [4.8, 2.3, -4.4], fov: 46 },
};

export const AUDIT_CAMERA_PRESET_IDS: readonly AuditCameraPresetId[] = [
  ...WORKSHOP_IDS,
  "overview_high",
  "overview_low",
  "tram_vista_a",
  "tram_vista_b",
  "catwalk_hub",
  "catwalk_north",
  "convergence_ne",
  "convergence_sw",
  "approval_console",
  "follow_deliverable",
] as const;
