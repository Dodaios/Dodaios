import { CanvasTexture, Mesh, MeshBasicMaterial, PlaneGeometry, SRGBColorSpace } from "three";

import { boltedPlate, column, ibeam, rod } from "../../world/parts";
import { BELT_TOP, BELT_WIDTH, BENCH_X, LEVEL_2, LIFT_X, SLED, span } from "../geometry";
import { rollerTable } from "../structure";
import { buildConsole, mover, type Console, type MachineContext } from "./common";

/**
 * The test bench at the top of the line. The sled rolls off the lift onto a
 * roller track, two pads locate it, and the plate stands under a lamp bar in
 * front of a wall display that names what was delivered. At its console the
 * person opens the real result.
 */

export const BENCH_SCREEN_PX = { width: 1280, height: 720 } as const;
const PAD_OPEN = 0.3;
/** Height of the wall display's middle above the bench deck. */
const DISPLAY_Y = 3.55;

export interface Bench {
  console: Console;
  /** The wall display's picture; draw on `canvas`, then set `texture.needsUpdate`. */
  canvas: HTMLCanvasElement;
  texture: CanvasTexture;
  /** `p` is how far the docking run is, 0 to 1; null means the pads' rest state. */
  animate: (p: number | null, docked: boolean) => void;
  /** The sled's x during a docking run. */
  sledX: (p: number) => number;
}

export function buildBench(context: MachineContext): Bench {
  const { batch } = context;
  // The roller track from the lift's landing to the bench, with a buffer at its end.
  rollerTable(batch, BENCH_X - 1.5, LIFT_X - 2.9, LEVEL_2);
  batch.box("hazard", 0.14, 0.4, BELT_WIDTH + 0.3, BENCH_X - 1.58, LEVEL_2 + BELT_TOP + 0.08, 0);
  batch.box("iron", 0.3, BELT_TOP, 0.3, BENCH_X - 1.7, LEVEL_2 + BELT_TOP / 2, 0);

  // The display wall behind the track: two posts, a bolted frame, a hood with the lamp bar.
  // It hangs high enough that the standing plate does not cover its lower lines.
  const wallZ = -1.75;
  const mid = LEVEL_2 + DISPLAY_Y;
  for (const dx of [-2.05, 2.05]) column(batch, BENCH_X + dx, wallZ, LEVEL_2, mid + 1.55, 0.22);
  ibeam(batch, "bronze", [BENCH_X - 2.2, mid + 1.55, wallZ], [BENCH_X + 2.2, mid + 1.55, wallZ], 0.3, 0.26);
  boltedPlate(batch, "bronzeDark", 4, 2.4, BENCH_X, mid, wallZ - 0.02, "z", 0.06);
  batch.box("iron", 3.76, 0.1, 0.12, BENCH_X, mid + 1.11, wallZ + 0.05);
  batch.box("iron", 3.76, 0.1, 0.12, BENCH_X, mid - 1.11, wallZ + 0.05);
  for (const dx of [-0.9, 0.9]) rod(batch, "iron", [BENCH_X + dx, mid + 1.45, wallZ], [BENCH_X + dx, mid + 0.45, wallZ + 1.6], 0.035, 6);
  batch.box("bronzeDark", 2.6, 0.12, 0.36, BENCH_X, mid + 0.4, wallZ + 1.65);
  batch.box("lamp", 2.3, 0.03, 0.14, BENCH_X, mid + 0.335, wallZ + 1.65);

  const canvas = document.createElement("canvas");
  canvas.width = BENCH_SCREEN_PX.width;
  canvas.height = BENCH_SCREEN_PX.height;
  const texture = new CanvasTexture(canvas);
  texture.colorSpace = SRGBColorSpace;
  texture.anisotropy = 8;
  const screen = new Mesh(new PlaneGeometry(3.56, 2), new MeshBasicMaterial({ map: texture, toneMapped: false }));
  screen.position.set(BENCH_X, mid, wallZ + 0.03);
  screen.name = "bench-display";
  context.movers.add(screen);

  // Locating pads on short rams, one from each side of the track.
  const reach = BELT_WIDTH / 2 + 0.2;
  const pads = [-1, 1].map((side) => {
    batch.box("iron", 0.26, BELT_TOP + 0.1, 0.2, BENCH_X, LEVEL_2 + (BELT_TOP + 0.1) / 2, side * (reach + 0.42));
    batch.cyl("bronze", 0.06, 0.4, BENCH_X, LEVEL_2 + BELT_TOP + 0.17, side * (reach + 0.5), "z", 12);
    const pad = mover(context, "bench-pad", (part) => {
      part.box("steel", 0.7, 0.2, 0.05, 0, 0, side * 0.025);
      part.cyl("chrome", 0.035, 0.5, 0, 0, side * 0.3, "z", 8);
    });
    pad.position.set(BENCH_X, LEVEL_2 + BELT_TOP + 0.17, 0);
    return { pad, side };
  });

  const console = buildConsole(context, BENCH_X + 1.7, LEVEL_2);
  const closed = SLED.width / 2;

  return {
    console,
    canvas,
    texture,
    sledX: (p) => LIFT_X + (BENCH_X - LIFT_X) * span(p, 0.04, 0.84),
    animate: (p, docked) => {
      const grip = p === null ? (docked ? 1 : 0) : span(p, 0.86, 1);
      for (const { pad, side } of pads) pad.position.z = side * (closed + PAD_OPEN * (1 - grip));
    },
  };
}
