import {
  BoxGeometry, BufferAttribute, CanvasTexture, Color, Group, Mesh, MeshBasicMaterial, MeshStandardMaterial, SRGBColorSpace,
} from "three";

import { Batch } from "../world/batch";
import type { FactoryMaterials } from "../world/materials";
import { PLATE, SLED, type SledPose } from "./geometry";

/**
 * The carrier: a sled that rides the belts with the order's piece on a
 * tilting bed. The bed lies flat while a machine works on the piece and
 * stands up between machines, so the plate faces the walkway.
 *
 * The sled is the one thing that is the same from the first machine to the
 * bench: same frame, same colour stripe, same plate.
 */

export const PLATE_PX = { width: 1024, height: 677 } as const;

export interface Sled {
  group: Group;
  /** Holds a produced 3D model in place of the plate. */
  modelSlot: Group;
  canvas: HTMLCanvasElement;
  texture: CanvasTexture;
  setPose: (pose: SledPose, tilt: number) => void;
  /** 0 = cold, 1 = fresh from the mould. */
  setHeat: (heat: number) => void;
  setHue: (colour: Color) => void;
  /** The stripe's light: steady, or blinking for a question, or red for a failure. */
  setSignal: (signal: "steady" | "ask" | "bad", time: number) => void;
  showPlate: (shown: boolean) => void;
  dispose: () => void;
}

export function buildSled(materials: FactoryMaterials): Sled {
  const group = new Group();
  group.name = "sled";

  // The frame: two skids, cross ties, a deck, and the posts that carry the lifting lugs.
  const frame = new Batch();
  for (const z of [-SLED.width / 2 + 0.05, SLED.width / 2 - 0.05]) {
    frame.box("steel", SLED.length, 0.07, 0.1, 0, 0.035, z);
    frame.box("bronzeDark", SLED.length - 0.1, 0.12, 0.06, 0, 0.13, z);
  }
  for (const x of [-0.6, 0, 0.6]) frame.box("iron", 0.08, 0.1, SLED.width - 0.1, x, 0.12, 0);
  frame.box("bronze", SLED.length - 0.2, 0.04, SLED.width - 0.06, 0, 0.2, 0);
  for (const side of [-1, 1]) {
    const x = side * SLED.lugX;
    for (const z of [-0.1, 0.1]) frame.box("bronzeDark", 0.1, SLED.lugY + 0.08 - 0.2, 0.03, x, 0.2 + (SLED.lugY + 0.08 - 0.2) / 2, z);
    frame.cyl("chrome", SLED.lugRadius, 0.26, x, SLED.lugY, 0, "z", 10);
    frame.box("iron", 0.14, 0.03, 0.26, x, 0.215, 0);
  }
  // The bed's hinge blocks on the walkway side and its rest on the far side.
  const hingeZ = PLATE.height / 2 + 0.02;
  for (const x of [-0.5, 0.5]) {
    frame.box("bronzeDark", 0.1, SLED.bed - 0.22, 0.08, x, 0.22 + (SLED.bed - 0.22) / 2 - 0.03, hingeZ);
    frame.cyl("steel", 0.025, 0.14, x, SLED.bed - 0.03, hingeZ, "x", 8);
    frame.box("iron", 0.08, SLED.bed - 0.25, 0.08, x, 0.22 + (SLED.bed - 0.25) / 2, -hingeZ + 0.1);
  }
  group.add(frame.build(materials, "sled-frame"));

  // The order's stripe and corner lights, in the order's own colour.
  const stripe = new MeshBasicMaterial({ color: "#3a2a18", toneMapped: false });
  for (const z of [-SLED.width / 2, SLED.width / 2]) {
    const band = new Mesh(new BoxGeometry(SLED.length - 0.16, 0.05, 0.012), stripe);
    band.position.set(0, 0.13, z + Math.sign(z) * 0.006);
    group.add(band);
  }
  for (const side of [-1, 1]) {
    const light = new Mesh(new BoxGeometry(0.07, 0.05, 0.07), stripe);
    light.position.set(side * SLED.lugX, SLED.lugY + 0.1, 0);
    group.add(light);
  }

  // The bed turns on the hinge; the plate lies on it.
  const bed = new Group();
  bed.position.set(0, SLED.bed - 0.03, hingeZ);
  group.add(bed);
  const tray = new Batch();
  tray.box("iron", PLATE.width + 0.08, 0.03, PLATE.height + 0.06, 0, 0.015, -hingeZ);
  tray.box("bronzeDark", PLATE.width + 0.1, 0.07, 0.03, 0, 0.05, -0.005);
  for (const x of [-PLATE.width / 2 - 0.035, PLATE.width / 2 + 0.035]) tray.box("bronzeDark", 0.03, 0.07, PLATE.height * 0.5, x, 0.05, -hingeZ * 0.55);
  bed.add(tray.build(materials, "sled-bed"));

  const canvas = document.createElement("canvas");
  canvas.width = PLATE_PX.width;
  canvas.height = PLATE_PX.height;
  const texture = new CanvasTexture(canvas);
  texture.colorSpace = SRGBColorSpace;
  texture.anisotropy = 8;
  const face = new MeshStandardMaterial({ map: texture, emissiveMap: texture, emissive: new Color(0.7, 0.7, 0.7), metalness: 0.35, roughness: 0.55 });
  const edge = new MeshStandardMaterial({ color: "#3b2a1a", metalness: 0.8, roughness: 0.5, emissive: new Color(0, 0, 0) });
  const geometry = new BoxGeometry(PLATE.width, PLATE.thickness, PLATE.height);
  const position = geometry.getAttribute("position");
  const uv = geometry.getAttribute("uv") as BufferAttribute;
  for (let index = 0; index < position.count; index += 1) {
    // The canvas' top edge is the plate's far edge, so the text is upright from the walkway.
    uv.setXY(index, position.getX(index) / PLATE.width + 0.5, 0.5 - position.getZ(index) / PLATE.height);
  }
  const plate = new Mesh(geometry, [edge, edge, face, edge, edge, edge]);
  plate.position.set(0, 0.03 + PLATE.thickness / 2, -hingeZ);
  plate.name = "plate";
  bed.add(plate);

  const modelSlot = new Group();
  modelSlot.position.set(0, 0.03, -hingeZ);
  bed.add(modelSlot);

  const hot = new Color(3.2, 0.9, 0.2);
  const cold = new Color(0.7, 0.7, 0.7);
  const hue = new Color("#8a6a3a");
  const off = new Color("#2a1d12");
  const red = new Color(3.4, 0.25, 0.1);

  return {
    group,
    modelSlot,
    canvas,
    texture,
    setPose: (pose, tilt) => {
      group.position.set(pose.x, pose.y, pose.z);
      group.rotation.z = pose.pitch;
      bed.rotation.x = tilt;
    },
    setHeat: (heat) => {
      face.emissive.copy(cold).lerp(hot, heat);
      edge.emissive.setRGB(heat * 2.6, heat * 0.6, heat * 0.1);
    },
    setHue: (colour) => { hue.copy(colour); },
    setSignal: (signal, time) => {
      if (signal === "bad") stripe.color.copy(red);
      else if (signal === "ask") stripe.color.copy(Math.sin(time * 6) > 0 ? hue : off).multiplyScalar(1.9);
      else stripe.color.copy(hue).multiplyScalar(1.5);
    },
    showPlate: (shown) => { plate.visible = shown; },
    dispose: () => {
      texture.dispose();
      face.dispose();
      edge.dispose();
      stripe.dispose();
      group.traverse((node) => {
        const mesh = node as Mesh;
        if (mesh.geometry) mesh.geometry.dispose();
      });
    },
  };
}
