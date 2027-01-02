import type { Group } from "three";

import { boltedPlate, column, ibeam } from "../../world/parts";
import { BELT_TOP, LEVEL_1, LIFT_X, NODE_X, SLED, span, type SledPose } from "../geometry";
import { buildConsole, mover, type Console, type MachineContext } from "./common";

/**
 * The transfer gripper: an overhead manipulator that takes the sled off the
 * last belt and sets it on the lift's cradle. A trolley runs on a beam, a
 * boom reaches out over the lift, a mast lowers a spreader, and two hooks
 * close under the sled's lifting lugs.
 *
 * The sled is never moved by its own animation here: it hangs on the hooks.
 * Its height is the hooks' height once they carry it, so there is no moment
 * where the piece floats or the hooks pass through a lug.
 */

const PICK_X = NODE_X.pick;
const BEAM_Y = LEVEL_1 + 5.1;
/** The trolley stops short of the lift shaft; the boom covers the rest. */
const TROLLEY_END = LIFT_X - 3.6;
const BOOM_REACH = LIFT_X - TROLLEY_END;
/** Height of a lug's underside above the belt, where a hook's finger carries it. */
const LUG_UNDER = SLED.lugY - SLED.lugRadius;
const REST_Y = LEVEL_1 + BELT_TOP;
const CARRY_LIFT = 1;
/** Half the gap between the two runway beams; the mast passes up between them. */
const RUNWAY_Z = 0.62;
/** A finger starts this far under the lug, so closing the hooks touches nothing. */
const CLEARANCE = 0.04;
const HOOK_OPEN = 0.2;
/** Spreader underside above the hook's finger top. */
const SHANK = 0.9;

export interface Gripper {
  console: Console;
  /**
   * `p` is how far the transfer is, 0 to 1; null at rest. Returns the sled's
   * pose while the gripper has it, or null while it stands on belt or cradle.
   */
  animate: (p: number | null, out: SledPose) => SledPose | null;
}

export function buildGripper(context: MachineContext): Gripper {
  const { batch } = context;

  // The runway: a beam along the line on two portal frames.
  const x0 = PICK_X - 2.4;
  const x1 = TROLLEY_END + 0.9;
  for (const dz of [-RUNWAY_Z, RUNWAY_Z]) {
    ibeam(batch, "bronze", [x0, BEAM_Y, dz], [x1, BEAM_Y, dz], 0.44, 0.26);
    batch.box("steel", x1 - x0, 0.03, 0.06, (x0 + x1) / 2, BEAM_Y + 0.235, dz);
    batch.box("hazard", 0.2, 0.3, 0.3, x1 - 0.1, BEAM_Y + 0.4, dz);
  }
  for (const x of [x0 + 0.3, x1 - 0.5]) {
    for (const dz of [-1.35, 1.35]) column(batch, x, dz, LEVEL_1, BEAM_Y + 0.2, 0.22);
    ibeam(batch, "bronzeDark", [x, BEAM_Y + 0.35, -1.35], [x, BEAM_Y + 0.35, 1.35], 0.3, 0.22);
  }
  boltedPlate(batch, "bronze", 1.6, 0.36, (x0 + x1) / 2, BEAM_Y + 0.02, RUNWAY_Z + 0.15, "z");
  // A cable chain's trough along the back beam.
  batch.box("iron", x1 - x0 - 1, 0.1, 0.16, (x0 + x1) / 2, BEAM_Y + 0.3, -RUNWAY_Z - 0.26);

  // The trolley: wheels on the beam's lower flange, a drive, and the boom's sleeve.
  const trolley = mover(context, "gripper-trolley", (part) => {
    // A frame across both beams, on four wheels that run on their rail strips.
    part.box("bronzeDark", 1.3, 0.2, RUNWAY_Z * 2 + 0.5, 0, 0.5, 0);
    for (const dx of [-0.46, 0.46]) {
      for (const dz of [-RUNWAY_Z, RUNWAY_Z]) part.cyl("steel", 0.085, 0.07, dx, 0.335, dz, "z", 12);
      // Hangers down between the beams to the boom's sleeve.
      part.box("iron", 0.1, 1.3, 0.44, dx, -0.2, 0);
    }
    part.box("iron", 0.4, 0.34, 0.36, -0.3, 0.76, 0.3);
    part.cyl("bronze", 0.14, 0.4, 0.2, 0.76, 0.3, "x", 12);
    // The sleeve the boom slides in.
    part.box("bronze", 1.5, 0.3, 0.4, 0.1, -0.84, 0);
    part.box("iron", 0.08, 0.36, 0.46, 0.84, -0.84, 0);
  });

  // The boom: a box section that telescopes out of the sleeve, with the mast's head at its end.
  const boom = mover(context, "gripper-boom", (part) => {
    part.box("steel", BOOM_REACH + 1.5, 0.2, 0.28, -(BOOM_REACH + 1.5) / 2 + 0.3, -0.84, 0);
    part.box("bronzeDark", 0.6, 0.44, 0.5, 0, -0.9, 0);
    part.cyl("bronze", 0.16, 0.5, 0, -0.62, 0, "z", 12);
  });

  // The mast: two guide tubes and a spreader with the hooks' slides.
  const mast = mover(context, "gripper-mast", (part) => {
    for (const dx of [-0.22, 0.22]) part.cyl("chrome", 0.045, 2.5, dx, SHANK + 0.3 + 1.25, 0, "y", 10);
    part.box("bronzeDark", 0.7, 0.16, 0.3, 0, SHANK + 0.36, 0);
    part.box("bronze", SLED.lugX * 2 + 0.7, 0.16, 0.2, 0, SHANK + 0.2, 0);
    part.box("hazard", SLED.lugX * 2 + 0.7, 0.05, 0.21, 0, SHANK + 0.1, 0);
    part.box("steel", SLED.lugX * 2 + 0.6, 0.04, 0.1, 0, SHANK + 0.3, 0);
  });
  // A hook: a slide on the spreader, a shank down past the lug, and a finger under it.
  const hooks = [-1, 1].map((side) => {
    const hook = mover(context, "gripper-hook", (part) => {
      part.box("bronzeDark", 0.2, 0.16, 0.26, 0, SHANK + 0.2, 0);
      part.box("steel", 0.045, SHANK + 0.14, 0.12, side * 0.085, SHANK / 2 + 0.03, 0);
      part.box("steel", 0.15, 0.05, 0.12, side * 0.03, -0.025, 0);
      part.box("steel", 0.03, 0.06, 0.12, -side * 0.04, 0.03, 0);
    });
    mast.add(hook);
    return { hook, side };
  });

  const console = buildConsole(context, PICK_X + 1.3, LEVEL_1);
  const place = (part: Group, x: number, y: number) => part.position.set(x, y, 0);

  return {
    console,
    animate: (p, out) => {
      const t = p ?? 0;
      // Travel: the trolley runs to the beam's end while the boom reaches out, then both return.
      const travel = span(t, 0.34, 0.62) - span(t, 0.86, 1);
      const trolleyX = PICK_X + (TROLLEY_END - PICK_X) * travel;
      const reach = BOOM_REACH * travel;
      const headX = trolleyX + reach;
      // The mast: down to the lugs, up with the load, down onto the cradle, up empty.
      const lowered = span(t, 0, 0.12) - span(t, 0.2, 0.34) + span(t, 0.62, 0.76) - span(t, 0.84, 0.96);
      const closed = span(t, 0.12, 0.2) - span(t, 0.78, 0.84);
      // The finger's top: under the lug with a little clearance when lowered, high when raised.
      const fingerY = REST_Y + LUG_UNDER - CLEARANCE + (CARRY_LIFT + CLEARANCE) * (1 - lowered);
      place(trolley, trolleyX, BEAM_Y);
      place(boom, headX, BEAM_Y);
      place(mast, headX, fingerY);
      for (const { hook, side } of hooks) hook.position.x = side * (SLED.lugX + HOOK_OPEN * (1 - closed));
      // The hooks carry the sled once they are closed and the fingers have risen to the lugs.
      const carried = p !== null && closed > 0.98 && t > 0.19 && t < 0.79;
      if (!carried) return null;
      out.x = headX;
      out.y = Math.max(REST_Y, fingerY - LUG_UNDER);
      out.z = 0;
      out.pitch = 0;
      return out;
    },
  };
}
