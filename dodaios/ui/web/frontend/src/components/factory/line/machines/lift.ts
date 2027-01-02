import { CylinderGeometry, Mesh, type Group } from "three";

import type { Frame, Walk } from "../../world/walk";
import { column, ibeam, railing, truss } from "../../world/parts";
import { BELT_TOP, LEVEL_1, LEVEL_2, LIFT_TRAVEL, LIFT_X, WALK_Z0, ease } from "../geometry";
import { rollerTable } from "../structure";
import { mover, type MachineContext } from "./common";

/**
 * The freight lift between the inspection level and the bench hall. Its
 * platform carries the sled's cradle on one side and people on the other, so
 * a person can ride up beside the piece they follow.
 */

const HALF = 2.8;
const Z0 = -1.9;
const Z1 = 4.6;
const TOP_Y = LEVEL_2 + 4.4;
/** Metres per second when it runs without a piece. */
const SPEED = 0.62;

export interface Lift {
  /** Metres above the lower landing. */
  travel: () => number;
  atBottom: () => boolean;
  atTop: () => boolean;
  moving: () => boolean;
  /**
   * Move the lift. `p` is the progress of a carrying run (0 to 1) and wins
   * over `want`, the landing it should go to by itself (0 lower, 1 upper).
   */
  animate: (dt: number, p: number | null, want: 0 | 1 | null) => void;
  /** Put it at a landing at once. */
  set: (level: 0 | 1) => void;
  /** Where its lamps hang, in the line's frame. */
  lamps: [number, number, number][];
}

export function buildLift(context: MachineContext, walk: Walk, frame: Frame, tag: string): Lift {
  const { batch, materials } = context;
  const x0 = LIFT_X - HALF;
  const x1 = LIFT_X + HALF;
  const lamps: [number, number, number][] = [];

  // Four masts, tied at the top, with the winch house on the back pair.
  for (const x of [x0 - 0.15, x1 + 0.15]) {
    for (const z of [Z0 - 0.2, Z1 + 0.2]) column(batch, x, z, LEVEL_1 - 3.4, TOP_Y, 0.34);
  }
  for (const z of [Z0 - 0.2, Z1 + 0.2]) truss(batch, "bronzeDark", [x0 - 0.15, TOP_Y, z], [x1 + 0.15, TOP_Y, z], 1.1, 0.22);
  for (const x of [x0 - 0.15, x1 + 0.15]) {
    ibeam(batch, "bronzeDark", [x, TOP_Y, Z0 - 0.2], [x, TOP_Y, Z1 + 0.2], 0.36, 0.24);
    ibeam(batch, "iron", [x, LEVEL_1 - 3.3, Z0 - 0.2], [x, LEVEL_1 - 3.3, Z1 + 0.2], 0.3, 0.2);
    // Guide rails on the masts' inner faces.
    for (const z of [Z0 - 0.2, Z1 + 0.2]) batch.box("steel", 0.06, TOP_Y - LEVEL_1 + 1, 0.1, x - Math.sign(x - LIFT_X) * 0.2, (TOP_Y + LEVEL_1 - 1) / 2, z);
  }
  batch.box("bronze", 2.6, 1.3, 1.5, LIFT_X, TOP_Y + 0.75, Z0 + 0.2);
  batch.box("iron", 1, 0.6, 0.8, LIFT_X + 1.6, TOP_Y + 0.4, Z0 + 0.2);
  // Lamps on the masts, so the ride is not a ride through the dark.
  for (const level of [LEVEL_1 + 3.4, LEVEL_2 + 3.4]) {
    batch.box("iron", 0.5, 0.06, 0.06, x1 - 0.1, level, Z1 + 0.2);
    batch.sphere("lamp", 0.1, x1 - 0.35, level - 0.08, Z1 + 0.2, 6);
    lamps.push([x1 - 0.35, level - 0.08, Z1 + 0.2]);
  }
  // The far side of the shaft is closed by a rail on each landing.
  railing(batch, [x1 + 0.3, LEVEL_1, Z0], [x1 + 0.3, LEVEL_1, Z1]);

  const drum = mover(context, "lift-drum", (part) => {
    part.cyl("bronzeDark", 0.42, 1.9, 0, 0, 0, "x", 18);
    for (const dx of [-0.95, 0.95]) part.cyl("iron", 0.56, 0.08, dx, 0, 0, "x", 18);
    part.box("iron", 0.1, 0.1, 1, 1.05, 0, 0);
  });
  drum.position.set(LIFT_X, TOP_Y + 0.75, Z0 + 1.25);

  // The platform: a deck in a frame, a rail on its open sides, the cradle's rollers.
  const platform = mover(context, "lift-platform", (part) => {
    part.box("grate", HALF * 2, 0.04, Z1 - Z0, LIFT_X, -0.02, (Z0 + Z1) / 2);
    for (const z of [Z0, Z1]) ibeam(part, "bronze", [x0, -0.22, z], [x1, -0.22, z], 0.36, 0.2);
    for (const x of [x0, LIFT_X, x1]) ibeam(part, "bronzeDark", [x, -0.22, Z0], [x, -0.22, Z1], 0.36, 0.2);
    part.box("hazard", HALF * 2, 0.045, 0.14, LIFT_X, -0.018, WALK_Z0 - 0.1);
    railing(part, [x1, 0, Z0], [x1, 0, Z1]);
    railing(part, [x0, 0, Z1], [x1, 0, Z1]);
    railing(part, [x0, 0, Z0], [x1, 0, Z0]);
    rollerTable(part, x0 + 0.1, LIFT_X + 1.1, 0);
    part.box("hazard", 0.1, 0.3, 1.5, LIFT_X + 1.16, BELT_TOP + 0.03, 0);
    // Guide shoes at the four corners, and the crosshead the cables hold.
    for (const x of [x0, x1]) {
      for (const z of [Z0 - 0.2, Z1 + 0.2]) part.box("brass", 0.26, 0.5, 0.2, x, 0.1, z);
    }
    for (const z of [Z0 - 0.2, Z1 + 0.2]) part.box("bronzeDark", HALF * 2 + 0.3, 0.2, 0.16, LIFT_X, 2.9, z);
    for (const x of [x0, x1]) {
      for (const z of [Z0 - 0.2, Z1 + 0.2]) part.box("bronzeDark", 0.14, 3, 0.14, x, 1.45, z);
    }
  });

  const counterweight = mover(context, "lift-counterweight", (part) => {
    part.box("iron", 2.2, 1.9, 0.5, 0, 0, 0);
    for (const dy of [-0.6, 0, 0.6]) part.box("rust", 2.3, 0.08, 0.56, 0, dy, 0);
  });

  // Cables: unit lengths that are stretched to reach the platform each frame.
  const cableGeometry = new CylinderGeometry(0.022, 0.022, 1, 6);
  cableGeometry.translate(0, -0.5, 0);
  const cables: Mesh[] = [];
  for (const x of [x0 + 0.4, x1 - 0.4]) {
    for (const z of [Z0 - 0.2, Z1 + 0.2]) {
      const cable = new Mesh(cableGeometry, materials.solid.steel);
      cable.position.set(x, TOP_Y - 0.2, z);
      context.movers.add(cable);
      cables.push(cable);
    }
  }
  const weightCable = new Mesh(cableGeometry, materials.solid.steel);
  weightCable.position.set(LIFT_X, TOP_Y - 0.2, Z0 - 0.75);
  context.movers.add(weightCable);

  let travel = 0;
  let moving = false;
  walk.add({
    frame, x0: x0 - 0.55, x1: x1 - 0.15, z0: WALK_Z0 - 0.35, z1: Z1 - 0.15, y0: LEVEL_1, y1: LEVEL_1, lift: () => travel, tag: `${tag}:lift`,
  });

  const place = (part: Group, y: number) => { part.position.y = y; };
  const apply = () => {
    place(platform, LEVEL_1 + travel);
    counterweight.position.set(LIFT_X, LEVEL_2 + 1 - travel, Z0 - 0.75);
    for (const cable of cables) cable.scale.y = TOP_Y - 0.2 - (LEVEL_1 + travel + 3);
    weightCable.scale.y = TOP_Y - 0.2 - (LEVEL_2 + 1.95 - travel);
    drum.rotation.x = travel / 0.42;
  };
  apply();

  return {
    lamps,
    travel: () => travel,
    atBottom: () => travel < 0.01,
    atTop: () => travel > LIFT_TRAVEL - 0.01,
    moving: () => moving,
    set: (level) => {
      travel = level * LIFT_TRAVEL;
      moving = false;
      apply();
    },
    animate: (dt, p, want) => {
      const before = travel;
      if (p !== null) travel = LIFT_TRAVEL * ease((p - 0.08) / 0.84);
      else if (want !== null) {
        const goal = want * LIFT_TRAVEL;
        travel += Math.max(-SPEED * dt, Math.min(SPEED * dt, goal - travel));
      }
      moving = Math.abs(travel - before) > 1e-5;
      if (moving) apply();
    },
  };
}
