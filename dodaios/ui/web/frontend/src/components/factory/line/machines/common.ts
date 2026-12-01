import { CanvasTexture, Group, Mesh, MeshBasicMaterial, PlaneGeometry, SRGBColorSpace, SphereGeometry } from "three";

import { Batch } from "../../world/batch";
import type { FactoryMaterials } from "../../world/materials";
import { boltedPlate } from "../../world/parts";
import { WALK_Z0 } from "../geometry";

/**
 * What every machine of a line shares: how a moving part is made, and the
 * console that says what the machine knows about the piece in front of it.
 */

export interface MachineContext {
  /** The line's fixed parts: welded into a few meshes at the end. */
  batch: Batch;
  /** Parent of every part that moves. */
  movers: Group;
  materials: FactoryMaterials;
}

/** A moving part: its own small weld, free to be placed every frame. */
export function mover(context: MachineContext, name: string, build: (batch: Batch) => void): Group {
  const batch = new Batch();
  build(batch);
  const group = batch.build(context.materials, name);
  context.movers.add(group);
  return group;
}

export interface Console {
  /** The screen's picture; draw on `canvas`, then set `texture.needsUpdate`. */
  canvas: HTMLCanvasElement;
  texture: CanvasTexture;
  lamp: MeshBasicMaterial;
  /** Where a person stands to read it, in the line's frame. */
  x: number;
  y: number;
}

export const CONSOLE_PX = { width: 640, height: 360 } as const;

/** A console on the walkway's edge: a pedestal, a tilted screen and a status lamp. */
export function buildConsole(context: MachineContext, x: number, level: number): Console {
  const z = WALK_Z0 - 0.32;
  const { batch } = context;
  batch.box("bronzeDark", 0.16, 0.95, 0.16, x, level + 0.475, z);
  batch.box("iron", 0.42, 0.05, 0.36, x, level + 0.025, z);
  batch.within(x, level + 1.12, z, 0, () => {
    batch.box("bronze", 0.82, 0.5, 0.1, 0, 0, 0);
    boltedPlate(batch, "bronzeDark", 0.86, 0.54, 0, 0, -0.06, "z", 0.02);
    batch.box("iron", 0.86, 0.05, 0.16, 0, 0.27, 0.02);
    for (const knob of [-0.3, -0.18]) batch.cyl("brass", 0.03, 0.05, knob, -0.31, 0.02, "y", 8);
    batch.box("iron", 0.16, 0.035, 0.05, 0.26, -0.31, 0.03);
  }, -0.5);

  const canvas = document.createElement("canvas");
  canvas.width = CONSOLE_PX.width;
  canvas.height = CONSOLE_PX.height;
  const texture = new CanvasTexture(canvas);
  texture.colorSpace = SRGBColorSpace;
  texture.anisotropy = 8;
  const screen = new Mesh(new PlaneGeometry(0.74, 0.42), new MeshBasicMaterial({ map: texture, toneMapped: false }));
  screen.position.set(x, level + 1.12, z);
  screen.rotation.x = -0.5;
  screen.translateZ(0.052);
  screen.name = "console-screen";
  context.movers.add(screen);

  const lamp = new MeshBasicMaterial({ color: "#2a211b", toneMapped: false });
  const bulb = new Mesh(new SphereGeometry(0.045, 10, 8), lamp);
  bulb.position.set(x + 0.33, level + 1.5, z - 0.1);
  bulb.name = "console-lamp";
  context.movers.add(bulb);
  batch.cyl("iron", 0.02, 0.24, x + 0.33, level + 1.36, z - 0.1, "y", 6);
  return { canvas, texture, lamp, x, y: level };
}
