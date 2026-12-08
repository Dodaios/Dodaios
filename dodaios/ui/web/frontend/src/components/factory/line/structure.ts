import { BoxGeometry, BufferAttribute, Mesh, type MeshStandardMaterial, type Texture } from "three";

import type { Batch } from "../world/batch";
import type { FactoryMaterials } from "../world/materials";
import { cageLamp, column, deck, ibeam, railing, rod, stairs, strut, truss } from "../world/parts";
import type { Frame, Walk } from "../world/walk";
import { PLAZA_INSET, PLAZA_RADIUS } from "../world/layout";
import {
  BELT_TOP, BELT_WIDTH, BENCH_X, DECK_Z0, DECK_Z1, INCLINE_X0, INCLINE_X1, LEVEL_0, LEVEL_1, LEVEL_2, LIFT_X, NODE_X, WALK_Z0, WALK_Z1,
  beltHeight,
} from "./geometry";

/**
 * A line's steelwork: the stop's platform and plaza, three decks, the stairs
 * between them, the conveyor frames and the girders everything hangs from.
 */

export type LampSpot = readonly [number, number, number];

/** A belt that can run: its texture scrolls with the carrier it moves. */
export interface Belt {
  mesh: Mesh;
  texture: Texture;
  /** Belt direction along the line: every belt runs towards +x. */
  length: number;
}

/** The tram's platform and the round plaza, in the stop's frame (+x inwards, z along the track). */
export function buildStop(batch: Batch, walk: Walk, frame: Frame, tag: string): LampSpot[] {
  const edge = -(PLAZA_INSET - 1.5);
  // The plaza: a round deck on a ring beam, with a hub the line's girders meet at.
  batch.cyl("grate", PLAZA_RADIUS + 0.35, 0.03, 0, -0.035, 0, "y", 28);
  batch.ring("bronzeDark", PLAZA_RADIUS + 0.3, 0.16, 0, -0.2, 0, "y", 28);
  batch.cyl("bronzeDark", 1.1, 0.5, 0, -0.3, 0, "y", 12);
  for (let spoke = 0; spoke < 8; spoke += 1) {
    const turn = (spoke / 8) * Math.PI * 2;
    ibeam(batch, "iron", [Math.cos(turn) * 1, -0.2, Math.sin(turn) * 1], [Math.cos(turn) * (PLAZA_RADIUS + 0.2), -0.2, Math.sin(turn) * (PLAZA_RADIUS + 0.2)], 0.26, 0.12);
  }
  walk.add({ frame, x0: 0, x1: 0, z0: 0, z1: 0, y0: 0, y1: 0, radius: PLAZA_RADIUS + 0.25, tag });
  // The platform along the track.
  // The platform stops where the plaza begins, so no two gratings lie in one plane.
  const inner = -(PLAZA_RADIUS - 0.5);
  deck(batch, walk, frame, edge, inner, -7, 7, 0, { tag, rails: { z0: true, z1: true }, walk: { x0: edge + 0.08, x1: inner + 0.75, z0: -6.8, z1: 6.8 } });
  railing(batch, [inner, 0, -7], [inner, 0, -2.5]);
  railing(batch, [inner, 0, 2.5], [inner, 0, 7]);
  batch.box("hazard", 0.3, 0.05, 14, edge + 0.15, 0.006, 0);
  railing(batch, [edge, 0, -7], [edge, 0, -2.3]);
  railing(batch, [edge, 0, 2.3], [edge, 0, 7]);
  // Brackets from the platform out to the track girder, and the stop's sign post.
  for (const z of [-6, 0, 6]) strut(batch, "bronzeDark", [edge, -0.5, z], [edge - 3.4, -1.6, z], 0.3, 0.3);
  column(batch, -4, 5.4, 0, 3.4, 0.2);
  batch.box("bronzeDark", 0.14, 1, 2.3, -4, 3.3, 5.4);
  const lamps: LampSpot[] = [];
  lamps.push(cageLamp(batch, -5.6, 3.9, -5.6, 0.5), cageLamp(batch, -5.6, 3.9, 5.6, 0.5));
  for (const z of [-5.6, 5.6]) rod(batch, "iron", [-5.6, 0, z], [-5.6, 4.4, z], 0.05, 6);
  return lamps;
}

/** A conveyor's frame between two points of the belt line: side channels, legs and end drums. */
function conveyorFrame(batch: Batch, x0: number, x1: number, floor: (x: number) => number): void {
  const y0 = beltHeight(x0);
  const y1 = beltHeight(x1);
  for (const side of [-BELT_WIDTH / 2 - 0.08, BELT_WIDTH / 2 + 0.08]) {
    strut(batch, "bronze", [x0, y0 - 0.16, side], [x1, y1 - 0.16, side], 0.3, 0.07);
    strut(batch, "hazard", [x0, y0 + 0.03, side], [x1, y1 + 0.03, side], 0.06, 0.09);
  }
  const legs = Math.max(1, Math.round((x1 - x0) / 2.6));
  for (let leg = 0; leg <= legs; leg += 1) {
    const x = x0 + ((x1 - x0) * leg) / legs;
    const top = beltHeight(x) - 0.3;
    const foot = floor(x);
    for (const side of [-BELT_WIDTH / 2 - 0.08, BELT_WIDTH / 2 + 0.08]) {
      strut(batch, "iron", [x, top, side], [x, foot, side * 1.25], 0.1, 0.1);
      batch.box("iron", 0.3, 0.04, 0.3, x, foot + 0.02, side * 1.25);
    }
    strut(batch, "iron", [x, (top + foot) / 2, -BELT_WIDTH / 2], [x, (top + foot) / 2, BELT_WIDTH / 2], 0.07, 0.07);
    // Idler rollers under the belt.
    batch.cyl("steel", 0.07, BELT_WIDTH, x, beltHeight(x) - 0.1, 0, "z", 10);
  }
  for (const x of [x0, x1]) {
    batch.cyl("steel", 0.15, BELT_WIDTH + 0.04, x, beltHeight(x) - 0.15, 0, "z", 16);
    for (const side of [-BELT_WIDTH / 2 - 0.12, BELT_WIDTH / 2 + 0.12]) batch.cyl("bronzeDark", 0.1, 0.1, x, beltHeight(x) - 0.15, side, "z", 10);
  }
}

/** A roller table inside a machine: driven rollers between two side rails. */
export function rollerTable(batch: Batch, x0: number, x1: number, level: number): void {
  const top = level + BELT_TOP;
  for (const side of [-BELT_WIDTH / 2 - 0.08, BELT_WIDTH / 2 + 0.08]) {
    batch.box("bronze", x1 - x0, 0.26, 0.08, (x0 + x1) / 2, top - 0.15, side);
  }
  const rollers = Math.max(2, Math.round((x1 - x0) / 0.3));
  for (let roller = 0; roller < rollers; roller += 1) {
    const x = x0 + ((x1 - x0) * (roller + 0.5)) / rollers;
    batch.cyl("chrome", 0.075, BELT_WIDTH, x, top - 0.075, 0, "z", 10);
  }
  for (const x of [x0 + 0.2, x1 - 0.2]) {
    for (const side of [-BELT_WIDTH / 2 - 0.08, BELT_WIDTH / 2 + 0.08]) batch.box("iron", 0.12, top - level - 0.2, 0.12, x, level + (top - level - 0.2) / 2, side);
  }
}

/** The belt itself, as a mesh of its own so its texture can scroll. */
function makeBelt(materials: FactoryMaterials, x0: number, x1: number): Belt {
  const y0 = beltHeight(x0);
  const y1 = beltHeight(x1);
  const length = Math.hypot(x1 - x0, y1 - y0);
  const geometry = new BoxGeometry(length, 0.05, BELT_WIDTH);
  const position = geometry.getAttribute("position");
  const uv = new Float32Array(position.count * 2);
  for (let index = 0; index < position.count; index += 1) {
    uv[index * 2] = position.getZ(index) / BELT_WIDTH + 0.5;
    uv[index * 2 + 1] = position.getX(index) / materials.beltTileM;
  }
  geometry.setAttribute("uv", new BufferAttribute(uv, 2));
  const texture = materials.beltTexture.clone();
  texture.needsUpdate = true;
  const material = (materials.solid.belt as MeshStandardMaterial).clone();
  material.map = texture;
  const mesh = new Mesh(geometry, material);
  mesh.position.set((x0 + x1) / 2, (y0 + y1) / 2 - 0.025, 0);
  mesh.rotation.z = Math.atan2(y1 - y0, x1 - x0);
  mesh.name = "belt";
  return { mesh, texture, length };
}

export interface LineStructure {
  belts: Belt[];
  lamps: LampSpot[];
}

/** Everything of a line that never moves, in the line's frame. */
export function buildStructure(batch: Batch, walk: Walk, frame: Frame, materials: FactoryMaterials, tag: string): LineStructure {
  const lamps: LampSpot[] = [];

  // Level 0: from the plaza to the foot of the incline.
  deck(batch, walk, frame, PLAZA_RADIUS - 0.2, INCLINE_X0 + 0.4, DECK_Z0, DECK_Z1, LEVEL_0, {
    tag, rails: { z1: true }, walk: { x0: 2.2, x1: INCLINE_X0 + 0.6, z0: WALK_Z0 - 0.4, z1: WALK_Z1 + 0.15 },
  });
  // Wide entry apron connecting the round plaza seamlessly to the Level 0 deck.
  walk.deck(frame, 1.8, 6.2, -3.2, WALK_Z1 + 0.15, LEVEL_0, tag);
  // A wider apron under the furnace, behind the first machine.
  deck(batch, walk, frame, 7.6, 16.4, -8.4, DECK_Z0, LEVEL_0, { tag, rails: { z0: true, x0: true, x1: true }, walk: null });

  // The stair beside the incline, level 0 to level 1.
  stairs(batch, walk, frame, INCLINE_X0, INCLINE_X1, WALK_Z0 - 0.15, WALK_Z1 + 0.15, LEVEL_0, LEVEL_1, tag);

  // Level 1: inspection, the gripper and the lift's lower landing.
  deck(batch, walk, frame, INCLINE_X1 - 0.3, LIFT_X - 3, DECK_Z0, DECK_Z1, LEVEL_1, {
    tag, rails: { z0: true }, walk: { x0: INCLINE_X1 - 0.5, x1: LIFT_X - 2.75, z0: WALK_Z0 - 0.4, z1: WALK_Z1 + 0.15 },
  });
  // Steel threshold lip bridging the small visual seam to the freight lift on Levels 1 & 2.
  batch.box("hazard", 0.24, 0.04, WALK_Z1 - WALK_Z0 + 0.5, LIFT_X - 2.9, LEVEL_1 - 0.015, (WALK_Z0 + WALK_Z1) / 2);
  batch.box("hazard", 0.24, 0.04, WALK_Z1 - WALK_Z0 + 0.5, LIFT_X - 2.9, LEVEL_2 - 0.015, (WALK_Z0 + WALK_Z1) / 2);
  railing(batch, [INCLINE_X1 + 4.2, LEVEL_1, DECK_Z1], [LIFT_X - 3, LEVEL_1, DECK_Z1]);
  // The landing the upper stair starts from.
  deck(batch, walk, frame, INCLINE_X1 + 0.4, INCLINE_X1 + 4.2, DECK_Z1, DECK_Z1 + 2.1, LEVEL_1, {
    tag, rails: { x0: true, z1: true }, walk: { x0: INCLINE_X1 + 0.35, x1: INCLINE_X1 + 4.5, z0: WALK_Z1 - 0.8, z1: DECK_Z1 + 1.98 },
  });
  stairs(batch, walk, frame, INCLINE_X1 + 4.2, LIFT_X - 4, DECK_Z1 + 0.15, DECK_Z1 + 1.95, LEVEL_1, LEVEL_2, tag);

  // Level 2: the bench hall, with an overlook at its far end.
  deck(batch, walk, frame, INCLINE_X1 - 5, LIFT_X - 3, DECK_Z0, DECK_Z1, LEVEL_2, {
    tag, rails: { x0: true, z0: true }, walk: { x0: INCLINE_X1 - 4.8, x1: BENCH_X - 3.0, z0: DECK_Z0 + 0.2, z1: WALK_Z1 + 0.15 },
  });
  walk.deck(frame, BENCH_X - 3.6, LIFT_X - 2.75, WALK_Z0 - 0.4, WALK_Z1 + 0.15, LEVEL_2, tag);
  railing(batch, [INCLINE_X1 - 5, LEVEL_2, DECK_Z1], [LIFT_X - 4, LEVEL_2, DECK_Z1]);
  deck(batch, walk, frame, LIFT_X - 4, LIFT_X - 3, DECK_Z1, DECK_Z1 + 2.1, LEVEL_2, {
    tag, rails: { x1: true, z1: true }, walk: { x0: LIFT_X - 4.4, x1: LIFT_X - 2.75, z0: WALK_Z1 - 0.8, z1: DECK_Z1 + 1.98 },
  });

  // Girders: two trusses under level 0 for the whole length, columns up through the levels.
  for (const z of [DECK_Z0 + 0.4, DECK_Z1 - 0.4]) {
    truss(batch, "bronzeDark", [-3, LEVEL_0 - 0.5, z], [LIFT_X + 4, LEVEL_0 - 0.5, z], 3, 0.34);
  }
  for (let x = 4; x <= LIFT_X + 4; x += 8) ibeam(batch, "iron", [x, LEVEL_0 - 3.3, DECK_Z0 + 0.4], [x, LEVEL_0 - 3.3, DECK_Z1 - 0.4], 0.3, 0.2);
  for (const x of [INCLINE_X1 - 0.3, INCLINE_X1 + 7, NODE_X.pick - 3, LIFT_X - 3]) {
    for (const z of [DECK_Z0 + 0.25, DECK_Z1 - 0.25]) {
      column(batch, x, z, LEVEL_0 - 0.5, LEVEL_2 - 0.35, 0.34);
    }
    ibeam(batch, "bronzeDark", [x, LEVEL_1 - 0.45, DECK_Z0], [x, LEVEL_1 - 0.45, DECK_Z1], 0.4, 0.22);
    ibeam(batch, "bronzeDark", [x, LEVEL_2 - 0.45, DECK_Z0], [x, LEVEL_2 - 0.45, DECK_Z1], 0.4, 0.22);
  }
  for (const z of [DECK_Z0 + 0.25, DECK_Z1 - 0.25]) column(batch, INCLINE_X1 - 5, z, LEVEL_0 - 0.5, LEVEL_2 - 0.35, 0.3);
  // Hangers: the far end of the line hangs from the roof.
  for (const x of [NODE_X.press + 4, INCLINE_X1 - 5, LIFT_X + 3.6]) {
    for (const z of [DECK_Z0 - 0.2, DECK_Z1 + 0.2]) {
      const top = x > INCLINE_X1 - 6 ? LEVEL_2 : LEVEL_0;
      rod(batch, "iron", [x, top - 0.4, z], [x, top + 64, z], 0.11, 6);
      batch.box("bronzeDark", 0.5, 0.5, 0.5, x, top - 0.3, z);
    }
  }
  // A brace back from the first truss bay to the plaza hub.
  for (const z of [DECK_Z0 + 0.4, DECK_Z1 - 0.4]) strut(batch, "bronzeDark", [0, -0.3, 0], [6, LEVEL_0 - 3.4, z], 0.3, 0.3);

  // Conveyors between the machines; each machine brings its own roller table.
  const floor0 = () => LEVEL_0;
  const floor1 = () => LEVEL_1;
  const spans: [number, number, (x: number) => number][] = [
    [NODE_X.cast + 1.7, NODE_X.press - 1.7, floor0],
    [NODE_X.press + 1.7, INCLINE_X0, floor0],
    [INCLINE_X0, INCLINE_X1, () => LEVEL_0 - 0.5],
    [INCLINE_X1, NODE_X.inspect - 1.9, floor1],
    [NODE_X.inspect + 1.9, NODE_X.pick - 1.4, floor1],
  ];
  const belts: Belt[] = [];
  for (const [x0, x1, floor] of spans) {
    conveyorFrame(batch, x0 + 0.06, x1 - 0.06, floor);
    belts.push(makeBelt(materials, x0 + 0.06, x1 - 0.06));
  }
  rollerTable(batch, NODE_X.pick - 1.3, NODE_X.pick + 1.1, LEVEL_1);
  batch.box("hazard", 0.1, 0.34, BELT_WIDTH + 0.3, NODE_X.pick + 1.15, LEVEL_1 + BELT_TOP + 0.05, 0);

  // Work lamps on posts along the walkway rail and under the upper decks.
  for (const [x, level] of [[8, LEVEL_0], [17, LEVEL_0], [25.5, LEVEL_0], [50, LEVEL_1], [57, LEVEL_1], [48, LEVEL_2], [56, LEVEL_2]] as const) {
    const overhead = level === LEVEL_1;
    if (overhead) {
      lamps.push(cageLamp(batch, x, LEVEL_2 - 0.9, WALK_Z0 + 0.6, 0.45));
    } else {
      rod(batch, "iron", [x, level, DECK_Z1], [x, level + 4.3, DECK_Z1], 0.05, 6);
      strut(batch, "iron", [x, level + 4.3, DECK_Z1], [x, level + 4.3, DECK_Z1 - 1.5], 0.06, 0.06);
      lamps.push(cageLamp(batch, x, level + 4.2, DECK_Z1 - 1.5, 0.12));
    }
  }
  for (const x of [34, 40]) {
    const level = beltHeight(x) - BELT_TOP;
    rod(batch, "iron", [x, level, WALK_Z1 + 0.15], [x, level + 4, WALK_Z1 + 0.15], 0.05, 6);
    lamps.push(cageLamp(batch, x, level + 4, WALK_Z1 - 0.5, 0.12));
  }
  return { belts, lamps };
}
