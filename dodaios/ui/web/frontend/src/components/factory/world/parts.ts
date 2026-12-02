import type { Batch } from "./batch";
import type { MaterialKey } from "./materials";
import type { Frame, Walk } from "./walk";

/**
 * The structural kit every line is built from: beams, trusses, decks, stairs,
 * railings and lamps, at one real scale. A deck or stair also tells `Walk`
 * where a person can stand on it.
 */

type Point = readonly [number, number, number];

/** A straight member of rectangular section between two points. */
export function strut(batch: Batch, material: MaterialKey, from: Point, to: Point, height: number, width: number): void {
  const dx = to[0] - from[0];
  const dy = to[1] - from[1];
  const dz = to[2] - from[2];
  const flat = Math.hypot(dx, dz);
  const length = Math.hypot(flat, dy);
  if (length < 1e-4) return;
  batch.within((from[0] + to[0]) / 2, (from[1] + to[1]) / 2, (from[2] + to[2]) / 2, Math.atan2(-dz, dx), () => {
    batch.box(material, length, height, width, 0, 0, 0);
  }, 0, Math.atan2(dy, flat));
}

/** A round rod or cable between two points. */
export function rod(batch: Batch, material: MaterialKey, from: Point, to: Point, radius: number, sides = 8): void {
  const dx = to[0] - from[0];
  const dy = to[1] - from[1];
  const dz = to[2] - from[2];
  const flat = Math.hypot(dx, dz);
  const length = Math.hypot(flat, dy);
  if (length < 1e-4) return;
  batch.within((from[0] + to[0]) / 2, (from[1] + to[1]) / 2, (from[2] + to[2]) / 2, Math.atan2(-dz, dx), () => {
    batch.cyl(material, radius, length, 0, 0, 0, "x", sides);
  }, 0, Math.atan2(dy, flat));
}

/** An I-beam between two points: two flanges and a web. */
export function ibeam(batch: Batch, material: MaterialKey, from: Point, to: Point, depth: number, width: number): void {
  const flange = Math.max(0.03, depth * 0.12);
  const dx = to[0] - from[0];
  const dy = to[1] - from[1];
  const dz = to[2] - from[2];
  const flat = Math.hypot(dx, dz);
  const length = Math.hypot(flat, dy);
  if (length < 1e-4) return;
  batch.within((from[0] + to[0]) / 2, (from[1] + to[1]) / 2, (from[2] + to[2]) / 2, Math.atan2(-dz, dx), () => {
    batch.box(material, length, flange, width, 0, depth / 2 - flange / 2, 0);
    batch.box(material, length, flange, width, 0, -depth / 2 + flange / 2, 0);
    batch.box(material, length, depth - flange * 2, Math.max(0.025, width * 0.14), 0, 0, 0);
  }, 0, Math.atan2(dy, flat));
}

/** A lattice girder in a vertical plane: two chords, posts and diagonals. */
export function truss(batch: Batch, material: MaterialKey, from: Point, to: Point, depth: number, chord = 0.22): void {
  const top: Point = [from[0], from[1], from[2]];
  const topEnd: Point = [to[0], to[1], to[2]];
  ibeam(batch, material, top, topEnd, chord, chord);
  ibeam(batch, material, [from[0], from[1] - depth, from[2]], [to[0], to[1] - depth, to[2]], chord, chord);
  const length = Math.hypot(to[0] - from[0], to[1] - from[1], to[2] - from[2]);
  const bays = Math.max(2, Math.round(length / (depth * 1.1)));
  for (let bay = 0; bay <= bays; bay += 1) {
    const t = bay / bays;
    const x = from[0] + (to[0] - from[0]) * t;
    const y = from[1] + (to[1] - from[1]) * t;
    const z = from[2] + (to[2] - from[2]) * t;
    strut(batch, material, [x, y, z], [x, y - depth, z], chord * 0.6, chord * 0.6);
    if (bay === bays) break;
    const n = (bay + 1) / bays;
    const nx = from[0] + (to[0] - from[0]) * n;
    const ny = from[1] + (to[1] - from[1]) * n;
    const nz = from[2] + (to[2] - from[2]) * n;
    if (bay % 2 === 0) strut(batch, material, [x, y, z], [nx, ny - depth, nz], chord * 0.5, chord * 0.5);
    else strut(batch, material, [x, y - depth, z], [nx, ny, nz], chord * 0.5, chord * 0.5);
  }
}

const RAIL_HEIGHT = 1.08;

/** A railing along a straight edge; it may climb with a stair. */
export function railing(batch: Batch, from: Point, to: Point): void {
  const length = Math.hypot(to[0] - from[0], to[1] - from[1], to[2] - from[2]);
  if (length < 0.2) return;
  const posts = Math.max(1, Math.round(length / 1.6));
  for (let post = 0; post <= posts; post += 1) {
    const t = post / posts;
    const x = from[0] + (to[0] - from[0]) * t;
    const y = from[1] + (to[1] - from[1]) * t;
    const z = from[2] + (to[2] - from[2]) * t;
    batch.box("iron", 0.06, RAIL_HEIGHT, 0.06, x, y + RAIL_HEIGHT / 2, z);
    batch.box("bronzeDark", 0.12, 0.03, 0.12, x, y + 0.015, z);
  }
  rod(batch, "bronzeDark", [from[0], from[1] + RAIL_HEIGHT, from[2]], [to[0], to[1] + RAIL_HEIGHT, to[2]], 0.032);
  rod(batch, "iron", [from[0], from[1] + RAIL_HEIGHT * 0.52, from[2]], [to[0], to[1] + RAIL_HEIGHT * 0.52, to[2]], 0.02, 6);
  strut(batch, "bronzeDark", [from[0], from[1] + 0.08, from[2]], [to[0], to[1] + 0.08, to[2]], 0.14, 0.015);
}

export interface DeckOptions {
  /** Which edges get a railing: -x, +x, -z, +z. */
  rails?: { x0?: boolean; x1?: boolean; z0?: boolean; z1?: boolean };
  /** The walkable part, when it is smaller than the deck (machines stand on the rest). */
  walk?: { x0: number; x1: number; z0: number; z1: number } | null;
  tag: string;
}

/** A flat deck of open grating on a frame of beams. */
export function deck(batch: Batch, walk: Walk, frame: Frame, x0: number, x1: number, z0: number, z1: number, y: number, options: DeckOptions): void {
  const width = x1 - x0;
  const depth = z1 - z0;
  const cx = (x0 + x1) / 2;
  const cz = (z0 + z1) / 2;
  batch.box("grate", width, 0.04, depth, cx, y - 0.02, cz);
  // Edge beams, then joists under the grating.
  ibeam(batch, "bronzeDark", [x0, y - 0.2, z0], [x1, y - 0.2, z0], 0.32, 0.16);
  ibeam(batch, "bronzeDark", [x0, y - 0.2, z1], [x1, y - 0.2, z1], 0.32, 0.16);
  ibeam(batch, "bronzeDark", [x0, y - 0.2, z0], [x0, y - 0.2, z1], 0.32, 0.16);
  ibeam(batch, "bronzeDark", [x1, y - 0.2, z0], [x1, y - 0.2, z1], 0.32, 0.16);
  const joists = Math.max(1, Math.round(width / 2.2));
  for (let joist = 1; joist < joists; joist += 1) {
    const x = x0 + (width * joist) / joists;
    ibeam(batch, "iron", [x, y - 0.16, z0], [x, y - 0.16, z1], 0.22, 0.1);
  }
  const rails = options.rails ?? {};
  if (rails.x0) railing(batch, [x0, y, z0], [x0, y, z1]);
  if (rails.x1) railing(batch, [x1, y, z0], [x1, y, z1]);
  if (rails.z0) railing(batch, [x0, y, z0], [x1, y, z0]);
  if (rails.z1) railing(batch, [x0, y, z1], [x1, y, z1]);
  if (options.walk === null) return;
  const area = options.walk ?? { x0: x0 + 0.3, x1: x1 - 0.3, z0: z0 + 0.3, z1: z1 - 0.3 };
  walk.deck(frame, area.x0, area.x1, area.z0, area.z1, y, options.tag);
}

/** A stair climbing along x between two levels, with a railing on each side. */
export function stairs(batch: Batch, walk: Walk, frame: Frame, x0: number, x1: number, z0: number, z1: number, y0: number, y1: number, tag: string): void {
  const rise = y1 - y0;
  const run = x1 - x0;
  const steps = Math.max(2, Math.round(Math.abs(rise) / 0.19));
  for (const z of [z0, z1]) {
    strut(batch, "bronzeDark", [x0, y0 - 0.14, z], [x1, y1 - 0.14, z], 0.3, 0.07);
    railing(batch, [x0, y0, z], [x1, y1, z]);
  }
  for (let step = 0; step < steps; step += 1) {
    const t = (step + 0.5) / steps;
    batch.box("grate", Math.abs(run) / steps + 0.03, 0.035, z1 - z0 - 0.1, x0 + run * t, y0 + rise * t - 0.02, (z0 + z1) / 2);
    batch.box("iron", 0.03, 0.05, z1 - z0 - 0.1, x0 + run * (step / steps), y0 + rise * t - 0.045, (z0 + z1) / 2);
  }
  const minX = Math.min(x0, x1);
  const maxX = Math.max(x0, x1);
  const lowY = x0 < x1 ? y0 : y1;
  const highY = x0 < x1 ? y1 : y0;
  const wz0 = z0 + 0.06;
  const wz1 = z1 - 0.06;
  walk.ramp(frame, minX, maxX, wz0, wz1, lowY, highY, tag);
  // Overlap lips at foot and head so stepping onto or off any stair never snags.
  walk.deck(frame, minX - 0.35, minX + 0.15, wz0, wz1, lowY, tag);
  walk.deck(frame, maxX - 0.15, maxX + 0.35, wz0, wz1, highY, tag);
}

/** A built-up column with a bolted foot. */
export function column(batch: Batch, x: number, z: number, y0: number, y1: number, size = 0.36, material: MaterialKey = "bronzeDark"): void {
  ibeam(batch, material, [x, y0, z], [x, y1, z], size, size);
  batch.box("iron", size * 1.7, 0.06, size * 1.7, x, y0 + 0.03, z);
  for (const [dx, dz] of [[-1, -1], [1, -1], [-1, 1], [1, 1]]) {
    batch.cyl("steel", 0.035, 0.06, x + dx * size * 0.62, y0 + 0.08, z + dz * size * 0.62, "y", 6);
  }
}

/** A caged work lamp on a short arm. Returns where its light sits, in the batch's frame. */
export function cageLamp(batch: Batch, x: number, y: number, z: number, reach = 0.6): Point {
  batch.cyl("iron", 0.03, reach, x, y + reach / 2, z, "y", 6);
  batch.cyl("bronzeDark", 0.16, 0.08, x, y - 0.02, z, "y", 10);
  batch.sphere("lamp", 0.085, x, y - 0.14, z, 8);
  for (let wire = 0; wire < 4; wire += 1) {
    const turn = (wire / 4) * Math.PI * 2;
    batch.cyl("iron", 0.008, 0.22, x + Math.cos(turn) * 0.11, y - 0.14, z + Math.sin(turn) * 0.11, "y", 4);
  }
  batch.ring("iron", 0.11, 0.008, x, y - 0.25, z, "y", 10);
  return [x, y - 0.14, z];
}

/** A hydraulic cylinder's fixed barrel, lying along `axis` from the given end. */
export function barrel(batch: Batch, x: number, y: number, z: number, length: number, radius: number, axis: "x" | "y" | "z"): void {
  // A negative length runs the barrel the other way along its axis.
  const way = Math.sign(length) || 1;
  const size = Math.abs(length);
  const at = (offset: number): Point => axis === "x" ? [x + way * offset, y, z] : axis === "y" ? [x, y + way * offset, z] : [x, y, z + way * offset];
  const centre = at(size / 2);
  batch.cyl("bronze", radius, size, centre[0], centre[1], centre[2], axis, 14);
  for (const offset of [0.04, size - 0.04]) {
    const cap = at(offset);
    batch.cyl("iron", radius * 1.22, 0.08, cap[0], cap[1], cap[2], axis, 14);
  }
  const gland = at(size + 0.03);
  batch.cyl("brass", radius * 0.62, 0.07, gland[0], gland[1], gland[2], axis, 12);
}

/** A plate held by a row of bolts along its long edges: the look of a riveted panel. */
export function boltedPlate(batch: Batch, material: MaterialKey, width: number, height: number, x: number, y: number, z: number, facing: "x" | "z", thickness = 0.03): void {
  if (facing === "z") {
    batch.box(material, width, height, thickness, x, y, z);
    const count = Math.max(2, Math.round(width / 0.28));
    batch.bolts("steel", [x - width / 2 + 0.07, y + height / 2 - 0.07, z], [x + width / 2 - 0.07, y + height / 2 - 0.07, z], count, 0.022, "z", thickness + 0.03);
    batch.bolts("steel", [x - width / 2 + 0.07, y - height / 2 + 0.07, z], [x + width / 2 - 0.07, y - height / 2 + 0.07, z], count, 0.022, "z", thickness + 0.03);
  } else {
    batch.box(material, thickness, height, width, x, y, z);
    const count = Math.max(2, Math.round(width / 0.28));
    batch.bolts("steel", [x, y + height / 2 - 0.07, z - width / 2 + 0.07], [x, y + height / 2 - 0.07, z + width / 2 - 0.07], count, 0.022, "x", thickness + 0.03);
    batch.bolts("steel", [x, y - height / 2 + 0.07, z - width / 2 + 0.07], [x, y - height / 2 + 0.07, z + width / 2 - 0.07], count, 0.022, "x", thickness + 0.03);
  }
}
