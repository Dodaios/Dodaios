import { AdditiveBlending, CylinderGeometry, Mesh, MeshBasicMaterial, Sprite, SpriteMaterial, Color, type Group } from "three";

import { barrel, boltedPlate, column, ibeam, rod } from "../../world/parts";
import { BELT_TOP, BELT_WIDTH, LEVEL_0, NODE_X, PLATE, SLED, span } from "../geometry";
import { rollerTable } from "../structure";
import { buildConsole, mover, type Console, type MachineContext } from "./common";

/**
 * The casting stand, the line's first machine. A ladle takes metal at the
 * furnace's tap, travels over the sled and pours a slab into a closed mould;
 * the mould lifts and the slab lies on the sled's bed, still glowing.
 *
 * It stands for the moment an order is placed. The pour is staging; the slab
 * it leaves carries the order's own words.
 */

const X = NODE_X.cast;
const BED_TOP = LEVEL_0 + BELT_TOP + SLED.bed;
/** The ladle's trunnion height and its two ends of travel along z. */
const TRUNNION_Y = LEVEL_0 + 3.05;
const TAP_Z = -3.25;
const POUR_Z = -0.62;
const POUR_TILT = 1.05;
const COPE_LIFT = 0.62;
const COPE_HEIGHT = 0.3;

export interface Caster {
  console: Console;
  /** `p` is how far the pour is, 0 to 1; null at rest. */
  animate: (p: number | null, time: number) => void;
  /** How hot the slab is right now, 0 to 1, for the plate's glow. */
  heat: (p: number | null) => number;
}

export function buildCaster(context: MachineContext): Caster {
  const { batch, materials } = context;
  rollerTable(batch, X - 1.6, X + 1.6, LEVEL_0);

  // The furnace: a banded vessel behind the stand with a tap towards the belt.
  const fz = -6.1;
  batch.lathe("bronze", [[1.5, 0], [2.3, 0.5], [2.35, 4.2], [1.6, 5.6], [0.95, 6.2], [0.95, 9.5]], X, LEVEL_0, fz, 22);
  batch.cyl("iron", 2.55, 0.5, X, LEVEL_0 + 0.25, fz, "y", 22);
  for (const band of [1.1, 2.3, 3.5, 4.3]) batch.ring("bronzeDark", 2.4, 0.11, X, LEVEL_0 + band, fz, "y", 22);
  for (let stud = 0; stud < 14; stud += 1) {
    const turn = (stud / 14) * Math.PI * 2;
    batch.cyl("steel", 0.05, 0.14, X + Math.cos(turn) * 2.42, LEVEL_0 + 2.9, fz + Math.sin(turn) * 2.42, "y", 6);
  }
  batch.box("iron", 1.3, 1.3, 0.3, X, LEVEL_0 + 1.5, fz + 2.3);
  batch.box("molten", 0.9, 0.9, 0.06, X, LEVEL_0 + 1.5, fz + 2.47);
  // The tap: a lined spout out over the ladle's filling place.
  batch.box("iron", 0.5, 0.3, 1.1, X, TRUNNION_Y + 0.95, fz + 2.75);
  batch.box("molten", 0.22, 0.05, 1.05, X, TRUNNION_Y + 1.08, fz + 2.78);
  batch.pipe("bronzeDark", [[X + 2, LEVEL_0 + 3.6, fz], [X + 3.6, LEVEL_0 + 3.6, fz], [X + 3.6, LEVEL_0 + 8, fz - 1.5], [X + 3.6, LEVEL_0 + 30, fz - 1.5]], 0.34);
  batch.pipe("iron", [[X - 2, LEVEL_0 + 2, fz], [X - 3.5, LEVEL_0 + 2, fz], [X - 3.5, LEVEL_0 + 0.3, fz + 1]], 0.2);

  // The gantry the ladle's bridge runs on: four columns, two runway beams along z.
  for (const dx of [-1.95, 1.95]) {
    column(batch, X + dx, TAP_Z - 0.4, LEVEL_0, LEVEL_0 + 4.75, 0.26);
    column(batch, X + dx, 1.22, LEVEL_0, LEVEL_0 + 4.75, 0.22);
    ibeam(batch, "bronze", [X + dx, LEVEL_0 + 4.9, TAP_Z - 0.7], [X + dx, LEVEL_0 + 4.9, 1.45], 0.34, 0.22);
    batch.box("hazard", 0.24, 0.1, 0.12, X + dx, LEVEL_0 + 5.1, 1.42);
  }
  ibeam(batch, "bronzeDark", [X - 1.95, LEVEL_0 + 4.6, TAP_Z - 0.4], [X + 1.95, LEVEL_0 + 4.6, TAP_Z - 0.4], 0.3, 0.2);
  boltedPlate(batch, "bronze", 1.5, 0.4, X, LEVEL_0 + 4.35, 1.3, "z");

  // Four short rams that lift the mould off the sled.
  const lugX = PLATE.width / 2 + 0.12;
  const lugZ = BELT_WIDTH / 2 + 0.2;
  for (const dx of [-lugX, lugX]) {
    for (const dz of [-lugZ, lugZ]) barrel(batch, X + dx, LEVEL_0 + 0.3, dz, BELT_TOP + 0.1, 0.07, "y");
  }

  // The mould's upper half: a flask with a pouring cup, on four lugs.
  const cope = mover(context, "cope", (part) => {
    part.box("iron", PLATE.width + 0.3, COPE_HEIGHT, 0.09, 0, COPE_HEIGHT / 2, PLATE.height / 2 + 0.09);
    part.box("iron", PLATE.width + 0.3, COPE_HEIGHT, 0.09, 0, COPE_HEIGHT / 2, -PLATE.height / 2 - 0.09);
    part.box("iron", 0.09, COPE_HEIGHT, PLATE.height + 0.26, PLATE.width / 2 + 0.1, COPE_HEIGHT / 2, 0);
    part.box("iron", 0.09, COPE_HEIGHT, PLATE.height + 0.26, -PLATE.width / 2 - 0.1, COPE_HEIGHT / 2, 0);
    part.box("bronzeDark", PLATE.width + 0.2, 0.06, PLATE.height + 0.2, 0, COPE_HEIGHT - 0.03, 0);
    part.lathe("bronze", [[0.06, 0], [0.09, 0.02], [0.2, 0.2], [0.23, 0.2], [0.23, 0.17]], 0, COPE_HEIGHT, 0, 12);
    for (const dx of [-lugX, lugX]) {
      for (const dz of [-lugZ, lugZ]) {
        part.box("bronze", 0.16, 0.07, Math.abs(dz) - PLATE.height / 2 + 0.05, dx, COPE_HEIGHT - 0.1, dz - Math.sign(dz) * (Math.abs(dz) - PLATE.height / 2) / 2);
        // The ram's rod, hanging from the lug into its barrel.
        part.cyl("chrome", 0.035, COPE_LIFT + 0.5, dx, COPE_HEIGHT - 0.1 - (COPE_LIFT + 0.5) / 2, dz, "y", 8);
      }
    }
  });
  cope.position.set(X, BED_TOP, 0);

  // The ladle's bridge: a beam across the runway with end trucks, and the bail the ladle hangs in.
  const bridge = mover(context, "ladle-bridge", (part) => {
    ibeam(part, "bronze", [-2.1, 5.25, 0], [2.1, 5.25, 0], 0.32, 0.26);
    for (const dx of [-1.95, 1.95]) {
      part.box("bronzeDark", 0.3, 0.3, 0.9, dx, 5.2, 0);
      for (const dz of [-0.3, 0.3]) part.cyl("steel", 0.1, 0.08, dx, 5.12, dz, "x", 12);
    }
    part.box("iron", 0.5, 0.36, 0.5, 0.9, 5.56, 0);
    part.cyl("bronzeDark", 0.2, 0.5, 0.35, 5.56, 0, "x", 12);
    for (const dx of [-0.72, 0.72]) {
      rod(part, "steel", [dx, 5.1, 0], [dx, TRUNNION_Y - LEVEL_0, 0], 0.035);
      part.box("bronzeDark", 0.09, 0.2, 0.2, dx, TRUNNION_Y - LEVEL_0, 0);
    }
  });
  const ladle = mover(context, "ladle", (part) => {
    part.lathe("iron", [[0, -0.45], [0.36, -0.45], [0.5, -0.36], [0.56, 0.3], [0.6, 0.35], [0.6, 0.31], [0.5, 0.28], [0.46, -0.3], [0, -0.33]], 0, 0, 0, 20);
    part.ring("bronze", 0.57, 0.035, 0, 0.05, 0, "y", 20);
    part.ring("bronze", 0.52, 0.03, 0, -0.25, 0, "y", 20);
    part.cyl("steel", 0.06, 1.5, 0, 0, 0, "x", 10);
    part.box("iron", 0.26, 0.08, 0.22, 0, 0.31, 0.6);
    part.cyl("molten", 0.47, 0.02, 0, 0.2, 0, "y", 18);
  });
  bridge.add(ladle);
  ladle.position.set(0, TRUNNION_Y - LEVEL_0, 0);

  // The stream and its glare at the cup.
  const streamMaterial = new MeshBasicMaterial({ map: materials.moltenTexture, color: new Color(3.4, 2.1, 1), toneMapped: false });
  const stream = new Mesh(new CylinderGeometry(0.03, 0.045, 1, 8), streamMaterial);
  stream.name = "pour-stream";
  context.movers.add(stream);
  const glare = new Sprite(new SpriteMaterial({ map: materials.glowTexture, color: new Color(1.8, 0.95, 0.35), transparent: true, depthWrite: false, blending: AdditiveBlending, toneMapped: false }));
  glare.name = "pour-glare";
  context.movers.add(glare);

  const console = buildConsole(context, X + 1.4, LEVEL_0);
  const cupY = BED_TOP + COPE_HEIGHT + 0.12;
  const lipDrop = TRUNNION_Y + 0.31 * Math.cos(POUR_TILT) - 0.6 * Math.sin(POUR_TILT);

  const pose = (part: Group, x: number, y: number, z: number) => part.position.set(x, y, z);

  return {
    console,
    heat: (p) => (p === null ? 0 : span(p, 0.4, 0.62)),
    animate: (p, time) => {
      if (p === null) {
        pose(cope, X, BED_TOP + COPE_LIFT, 0);
        pose(bridge, X, LEVEL_0, TAP_Z);
        ladle.rotation.x = 0;
        stream.visible = false;
        glare.visible = false;
        return;
      }
      const coped = span(p, 0, 0.1) - span(p, 0.72, 0.86);
      pose(cope, X, BED_TOP + COPE_LIFT * (1 - coped), 0);
      const out = span(p, 0.05, 0.3) - span(p, 0.7, 0.9);
      pose(bridge, X, LEVEL_0, TAP_Z + (POUR_Z - TAP_Z) * out);
      const tilt = span(p, 0.3, 0.4) - span(p, 0.62, 0.7);
      ladle.rotation.x = POUR_TILT * tilt;
      const pouring = span(p, 0.385, 0.42) - span(p, 0.6, 0.63);
      stream.visible = pouring > 0.02;
      glare.visible = stream.visible;
      if (stream.visible) {
        const length = lipDrop - cupY;
        stream.scale.set(0.6 + pouring * 0.6 + Math.sin(time * 31) * 0.08, length, 0.6 + pouring * 0.6);
        stream.position.set(X, cupY + length / 2, 0);
        streamMaterial.map?.offset.set(0, -time * 1.7);
        glare.position.set(X, cupY + 0.05, 0.02);
        glare.scale.setScalar(0.45 + pouring * 0.45 + Math.sin(time * 23) * 0.06);
      }
    },
  };
}
