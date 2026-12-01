import { AdditiveBlending, BoxGeometry, Color, Mesh, MeshBasicMaterial, Sprite, SpriteMaterial } from "three";

import type { PieceKind } from "../../data/orders";
import { barrel, boltedPlate } from "../../world/parts";
import { BELT_TOP, BELT_WIDTH, LEVEL_0, NODE_X, PLATE, SLED, ease, span } from "../geometry";
import { rollerTable } from "../structure";
import { buildConsole, mover, type Console, type MachineContext } from "./common";

/**
 * The press, the second machine. Two rams locate the sled, the platen comes
 * down on its four columns until the die meets the slab, and when it lifts
 * the slab carries what the order produced: for code, the changed file's name
 * and its changed lines.
 *
 * The stroke is staging. What it leaves on the plate is the recorded output.
 *
 * The same frame carries a tool for each kind of output. For a picture a
 * glass exposure head stops a hand above the plate and lights it. For a 3D
 * model a hood comes down over the bed and lifts again: the model is shown
 * only once its file exists, whole, and never as if it grew in the machine.
 */

const X = NODE_X.press;
/** Where the die's face stops: the top of a slab lying on the bed. */
const CONTACT_Y = LEVEL_0 + BELT_TOP + SLED.bed + PLATE.thickness;
const OPEN_Y = CONTACT_Y + 1.55;
const COLUMN_TOP = LEVEL_0 + 4.7;
const CLAMP_OPEN = 0.42;
/** How far above the slab each tool stops: the die meets it, the glass hovers, the hood's rim does. */
const STOP_ABOVE: Record<PieceKind, number> = { code: 0, image: 0.07, model: 0.66 };
const HOOD_HEIGHT = 0.66;

export interface Press {
  console: Console;
  /** `p` is how far the stroke is, 0 to 1; null at rest. */
  animate: (p: number | null, time: number, dt: number) => void;
  /** Fit the tool for the kind of output the order makes. */
  setKind: (kind: PieceKind) => void;
}

export function buildPress(context: MachineContext): Press {
  const { batch, materials } = context;
  rollerTable(batch, X - 1.6, X + 1.6, LEVEL_0);

  // The bed: a heavy bolster under the table, on a bolted foot.
  batch.box("iron", 2.9, 0.5, 2.5, X, LEVEL_0 + 0.25, 0);
  batch.box("bronzeDark", 2.5, 0.2, 2.1, X, LEVEL_0 + 0.6, 0);
  batch.bolts("steel", [X - 1.3, LEVEL_0 + 0.52, 1.1], [X + 1.3, LEVEL_0 + 0.52, 1.1], 8, 0.04, "y", 0.06);
  // Four columns with their nuts, and the crown they carry.
  for (const dx of [-1.08, 1.08]) {
    for (const dz of [-0.98, 0.98]) {
      batch.cyl("chrome", 0.105, COLUMN_TOP - LEVEL_0 - 0.5, X + dx, (COLUMN_TOP + LEVEL_0 + 0.5) / 2, dz, "y", 16);
      batch.cyl("bronzeDark", 0.2, 0.22, X + dx, LEVEL_0 + 0.72, dz, "y", 6);
      batch.cyl("bronzeDark", 0.2, 0.26, X + dx, COLUMN_TOP + 0.75, dz, "y", 6);
    }
  }
  batch.box("bronze", 2.9, 0.9, 2.7, X, COLUMN_TOP + 0.2, 0);
  boltedPlate(batch, "bronzeDark", 2.4, 0.6, X, COLUMN_TOP + 0.2, 1.36, "z");
  batch.box("iron", 3, 0.12, 2.8, X, COLUMN_TOP - 0.28, 0);
  // The main cylinder hangs from the crown; an accumulator stands on top.
  batch.cyl("bronze", 0.36, 0.95, X, COLUMN_TOP - 0.75, 0, "y", 18);
  batch.cyl("iron", 0.42, 0.1, X, COLUMN_TOP - 1.2, 0, "y", 18);
  batch.cyl("bronze", 0.3, 1.3, X - 0.7, COLUMN_TOP + 1.3, -0.4, "y", 14);
  batch.sphere("bronze", 0.3, X - 0.7, COLUMN_TOP + 1.95, -0.4, 12);
  batch.pipe("bronzeDark", [[X - 0.7, COLUMN_TOP + 0.7, -0.4], [X - 0.1, COLUMN_TOP + 0.75, -0.2], [X, COLUMN_TOP + 0.66, 0]], 0.06);

  // The pump set behind the press: tank, motor, and the lines up to the crown.
  const pz = -2.75;
  batch.box("bronzeDark", 1.9, 0.9, 1, X - 0.2, LEVEL_0 + 0.5, pz);
  batch.cyl("bronze", 0.34, 0.95, X + 0.35, LEVEL_0 + 1.3, pz, "x", 14);
  batch.box("iron", 0.5, 0.42, 0.56, X - 0.75, LEVEL_0 + 1.16, pz);
  batch.pipe("bronzeDark", [[X - 0.2, LEVEL_0 + 0.95, pz + 0.4], [X - 0.2, LEVEL_0 + 3.4, pz + 0.75], [X - 0.2, COLUMN_TOP - 0.1, -1.36]], 0.07);
  batch.pipe("iron", [[X + 0.5, LEVEL_0 + 0.95, pz + 0.4], [X + 0.5, LEVEL_0 + 3.1, pz + 0.75], [X + 0.5, COLUMN_TOP - 0.1, -1.36]], 0.05);
  const flywheel = mover(context, "press-flywheel", (part) => {
    part.ring("iron", 0.5, 0.07, 0, 0, 0, "x", 22);
    part.cyl("bronzeDark", 0.12, 0.16, 0, 0, 0, "x", 10);
    for (let spoke = 0; spoke < 3; spoke += 1) {
      part.within(0, 0, 0, 0, () => part.box("iron", 0.06, 0.98, 0.08, 0, 0, 0), (spoke / 3) * Math.PI);
    }
  });
  flywheel.position.set(X + 0.98, LEVEL_0 + 1.3, pz);

  // Two locating rams, one from each side, with a pad that meets the sled.
  const reach = BELT_WIDTH / 2 + 0.22;
  const clamps = [-1, 1].map((side) => {
    barrel(batch, X, LEVEL_0 + BELT_TOP + 0.17, side * (reach + 0.62), -side * 0.5, 0.06, "z");
    batch.box("iron", 0.3, BELT_TOP + 0.1, 0.2, X, LEVEL_0 + (BELT_TOP + 0.1) / 2, side * (reach + 0.4));
    const clamp = mover(context, "press-clamp", (part) => {
      part.box("steel", 0.6, 0.2, 0.05, 0, 0, side * 0.025);
      part.box("hazard", 0.6, 0.05, 0.052, 0, 0.125, side * 0.025);
      part.cyl("chrome", 0.035, 0.55, 0, 0, side * 0.32, "z", 8);
    });
    clamp.position.set(X, LEVEL_0 + BELT_TOP + 0.17, 0);
    return { clamp, side };
  });

  // The platen: a block that slides on the columns, the die under it, the ram's rod above.
  const platen = mover(context, "press-platen", (part) => {
    part.box("bronze", 2.5, 0.42, 2.3, 0, 0.33, 0);
    part.box("bronzeDark", 2.6, 0.08, 2.4, 0, 0.56, 0);
    for (const dx of [-1.08, 1.08]) {
      for (const dz of [-0.98, 0.98]) part.cyl("brass", 0.17, 0.56, dx, 0.34, dz, "y", 14);
    }
    part.box("iron", PLATE.width + 0.16, 0.1, PLATE.height + 0.16, 0, 0.07, 0);
    part.box("steel", PLATE.width, 0.035, PLATE.height, 0, 0.0175, 0);
    part.cyl("chrome", 0.17, 2, 0, 1.56, 0, "y", 16);
    part.bolts("steel", [-1, 0.61, 0.6], [1, 0.61, 0.6], 6, 0.035, "y", 0.05);
  });

  // The exposure head: a pane of glass under the die that lights while it hovers over the plate.
  const glass = new MeshBasicMaterial({ color: new Color(0.05, 0.07, 0.08), toneMapped: false });
  const lens = new Mesh(new BoxGeometry(PLATE.width + 0.04, 0.03, PLATE.height + 0.04), glass);
  lens.position.y = -0.015;
  lens.visible = false;
  platen.add(lens);
  // The hood: a bell of plate that covers the bed while a model's file is taken.
  const hood = mover(context, "press-hood", (part) => {
    part.box("bronzeDark", PLATE.width + 0.2, HOOD_HEIGHT, 0.03, 0, -HOOD_HEIGHT / 2, PLATE.height / 2 + 0.08);
    part.box("bronzeDark", PLATE.width + 0.2, HOOD_HEIGHT, 0.03, 0, -HOOD_HEIGHT / 2, -PLATE.height / 2 - 0.08);
    part.box("bronzeDark", 0.03, HOOD_HEIGHT, PLATE.height + 0.16, PLATE.width / 2 + 0.085, -HOOD_HEIGHT / 2, 0);
    part.box("bronzeDark", 0.03, HOOD_HEIGHT, PLATE.height + 0.16, -PLATE.width / 2 - 0.085, -HOOD_HEIGHT / 2, 0);
    part.box("hazard", PLATE.width + 0.24, 0.05, 0.035, 0, -HOOD_HEIGHT + 0.03, PLATE.height / 2 + 0.085);
    part.bolts("steel", [-0.6, -0.1, PLATE.height / 2 + 0.1], [0.6, -0.1, PLATE.height / 2 + 0.1], 6, 0.025, "z", 0.04);
  });
  hood.visible = false;
  platen.add(hood);
  let kind: PieceKind = "code";

  const flash = new Sprite(new SpriteMaterial({ map: materials.glowTexture, color: new Color(3.2, 2.2, 1.2), transparent: true, depthWrite: false, blending: AdditiveBlending, toneMapped: false }));
  flash.position.set(X, CONTACT_Y + 0.05, 0.3);
  flash.visible = false;
  context.movers.add(flash);

  const console = buildConsole(context, X + 1.9, LEVEL_0);
  const closed = SLED.width / 2;
  let spin = 0;

  return {
    console,
    setKind: (next) => {
      kind = next;
      lens.visible = next === "image";
      hood.visible = next === "model";
    },
    animate: (p, time, dt) => {
      const stroke = p === null ? 0 : span(p, 0.14, 0.3) * 0.86 + span(p, 0.3, 0.4) * 0.14 - span(p, 0.5, 0.78);
      const stop = CONTACT_Y + STOP_ABOVE[kind];
      platen.position.set(X, stop + (OPEN_Y - stop) * (1 - ease(stroke)), 0);
      const grip = p === null ? 0 : span(p, 0.04, 0.12) - span(p, 0.8, 0.88);
      for (const { clamp, side } of clamps) clamp.position.z = side * (closed + CLAMP_OPEN * (1 - grip));
      // The pump runs while the platen moves.
      const working = p !== null && p > 0.1 && p < 0.8;
      spin += dt * (working ? 9 : 0.6);
      flywheel.rotation.x = spin;
      const strike = p === null ? 0 : Math.max(0, 1 - Math.abs(p - 0.42) / 0.05);
      // A die strikes sparks; the glass lights for the length of the exposure; a hood does neither.
      const exposing = kind === "image" && p !== null ? span(p, 0.36, 0.4) - span(p, 0.5, 0.56) : 0;
      glass.color.setRGB(0.05 + exposing * 2.2, 0.07 + exposing * 2.4, 0.08 + exposing * 2.6);
      flash.visible = kind === "code" && strike > 0;
      if (flash.visible) flash.scale.setScalar(0.5 + strike * 1.1 + Math.sin(time * 61) * 0.1);
    },
  };
}
