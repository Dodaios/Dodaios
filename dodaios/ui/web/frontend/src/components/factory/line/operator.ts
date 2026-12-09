import {
  CanvasTexture, Color, Group, Mesh, MeshBasicMaterial, MeshStandardMaterial, RingGeometry, SRGBColorSpace, Sprite, SpriteMaterial,
  type Texture,
} from "three";

import { agentLogoAsset } from "@/components/agentic/AgentMark";
import { mascotSolidFor } from "@/components/agentic/sidePanel/sim/mascotGeometry";
import { mascotSpecFor } from "@/components/agentic/sidePanel/sim/mascotSpecs";

import type { OrderState } from "../data/orders";

/**
 * An order's operator: its coding agent, as that agent's own mark given
 * depth. It stands at the machine its piece is at and hops along the walkway
 * when the piece moves on. No arms and no rig: who it is must be readable at
 * a glance, and that is the mark's job.
 *
 * The figure is the one the Agents board already draws (`mascotSpecs`), so an
 * agent looks the same in both places.
 */

const HEIGHT_M = 1.45;
const HOP_M_PER_S = 3.4;
const TAG_PX = { width: 512, height: 140 } as const;
const EYE = "#1b1a19";

const MAX_PICTURE_CACHE = 24;
const pictures = new Map<string, CanvasTexture>();

function rememberPicture(url: string, texture: CanvasTexture): void {
  const existing = pictures.get(url);
  if (existing && existing !== texture) existing.dispose();
  pictures.delete(url);
  pictures.set(url, texture);
  while (pictures.size > MAX_PICTURE_CACHE) {
    const oldest = pictures.keys().next().value;
    if (oldest === undefined) break;
    pictures.get(oldest)?.dispose();
    pictures.delete(oldest);
  }
}

/** Dispose all cached operator mark textures (e.g. on factory teardown). */
export function disposeOperatorPictureCache(): void {
  for (const texture of pictures.values()) texture.dispose();
  pictures.clear();
}

/** A mark's file as a texture, for marks whose colour is a gradient. */
function pictureFor(url: string, ready: (texture: Texture) => void): void {
  const known = pictures.get(url);
  if (known) {
    // Refresh LRU order.
    pictures.delete(url);
    pictures.set(url, known);
    ready(known);
    return;
  }
  const image = new Image();
  image.onload = () => {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 512;
    const context = canvas.getContext("2d");
    if (!context) return;
    // Laid down a few pixels off in every direction first, so the sides take the edge's colour.
    for (const [dx, dy] of [[-6, 0], [6, 0], [0, -6], [0, 6], [0, 0]]) context.drawImage(image, dx, dy, 512, 512);
    const texture = new CanvasTexture(canvas);
    texture.colorSpace = SRGBColorSpace;
    rememberPicture(url, texture);
    ready(texture);
  };
  image.src = url;
}

export interface Operator {
  group: Group;
  tagCanvas: HTMLCanvasElement;
  tagTexture: CanvasTexture;
  /** Stand it somewhere at once. */
  place: (x: number, y: number, z: number) => void;
  /**
   * Move it towards its machine and play its state. `ground` gives the
   * walkway's height at an x; `faceX/faceZ` is where the person is, in the
   * line's frame, or null when nobody is near.
   */
  update: (dt: number, time: number, target: { x: number; y: number; z: number }, ground: (x: number) => number, state: OrderState, face: { x: number; z: number } | null, still: boolean) => void;
  position: () => { x: number; y: number; z: number };
  showTag: (shown: boolean) => void;
  dispose: () => void;
}

export function buildOperator(agent: string, hue: Color): Operator {
  const group = new Group();
  group.name = `operator:${agent}`;
  const body = new Group();
  group.add(body);
  const spec = mascotSpecFor(agent);
  const solid = mascotSolidFor(agent);
  const owned: (MeshStandardMaterial | MeshBasicMaterial | SpriteMaterial)[] = [];
  const paint = spec?.paint ?? "ink";
  const pictured = new MeshStandardMaterial({ color: "#8f8f8f", roughness: 0.7, metalness: 0, emissive: new Color(0.12, 0.12, 0.12) });
  owned.push(pictured);
  if (paint === "picture") {
    const url = agentLogoAsset(agent)?.url;
    if (url) pictureFor(url, (texture) => { pictured.map = texture; pictured.emissiveMap = texture; pictured.needsUpdate = true; });
  }
  for (const part of solid.parts) {
    let material: MeshStandardMaterial;
    if (part.eye) material = new MeshStandardMaterial({ color: EYE, roughness: 0.3 });
    else if (paint === "picture") material = pictured;
    else {
      // A single-colour glyph is drawn pale, the way it reads on the app's dark theme.
      const colour = paint === "flat" && part.fill ? part.fill : "#bdb6aa";
      // A little of its own light, so the mark keeps its colour under the works' orange lamps.
      material = new MeshStandardMaterial({ color: new Color(colour).multiplyScalar(0.55), roughness: 0.7, metalness: 0, emissive: new Color(colour).multiplyScalar(0.14) });
    }
    if (material !== pictured) owned.push(material);
    body.add(new Mesh(part.geometry, material));
  }
  body.scale.setScalar(HEIGHT_M);

  // The ring it stands in: the order's colour, so figure, sled and console read as one.
  const ringMaterial = new MeshBasicMaterial({ color: hue.clone(), toneMapped: false, transparent: true, opacity: 0.95 });
  owned.push(ringMaterial);
  const ring = new Mesh(new RingGeometry(0.62, 0.74, 40), ringMaterial);
  ring.rotation.x = -Math.PI / 2;
  ring.position.y = 0.03;
  group.add(ring);

  const tagCanvas = document.createElement("canvas");
  tagCanvas.width = TAG_PX.width;
  tagCanvas.height = TAG_PX.height;
  const tagTexture = new CanvasTexture(tagCanvas);
  tagTexture.colorSpace = SRGBColorSpace;
  const tagMaterial = new SpriteMaterial({ map: tagTexture, transparent: true, depthWrite: false, toneMapped: false });
  owned.push(tagMaterial);
  const tag = new Sprite(tagMaterial);
  tag.scale.set(1.9, 1.9 * (TAG_PX.height / TAG_PX.width), 1);
  tag.position.y = HEIGHT_M + 0.62;
  group.add(tag);

  let placed = false;
  let hop = 0;
  const amber = new Color(1, 0.6, 0.06);
  const red = new Color(1, 0.12, 0.05);
  const base = hue.clone();

  return {
    group,
    tagCanvas,
    tagTexture,
    place: (x, y, z) => {
      group.position.set(x, y, z);
      placed = true;
    },
    position: () => group.position,
    showTag: (shown) => { tag.visible = shown; },
    update: (dt, time, target, ground, state, face, still) => {
      if (!placed) {
        group.position.set(target.x, target.y, target.z);
        placed = true;
      }
      const dx = target.x - group.position.x;
      const dz = target.z - group.position.z;
      const far = Math.hypot(dx, dz);
      let air = 0;
      let lean = 0;
      let stretch = 0;
      let yaw = body.rotation.y;
      if (far > 0.05) {
        // On its way: one hop per stride, landing on the walkway each time.
        const step = Math.min(far, HOP_M_PER_S * Math.min(dt, 0.05));
        group.position.x += (dx / far) * step;
        group.position.z += (dz / far) * step;
        hop += step * 2.1;
        const beat = Math.abs(Math.sin(hop));
        air = still ? 0 : beat * 0.42;
        stretch = still ? 0 : (beat - 0.5) * 0.1;
        yaw = Math.atan2(dx, dz);
        group.position.y = far < 0.4 ? target.y : ground(group.position.x);
      } else {
        group.position.set(target.x, target.y, target.z);
        hop = 0;
        if (face) yaw = Math.atan2(face.x - target.x, face.z - target.z);
        else yaw = 0;
        if (state === "question") {
          // It wants the person: a high hop, then a rest.
          const beat = (time * 0.7) % 1;
          air = still ? 0 : beat < 0.34 ? Math.sin((beat / 0.34) * Math.PI) * 0.5 : 0;
        } else if (state === "failed" || state === "stopped") {
          lean = 0.4;
        } else if (state === "working") {
          const beat = (Math.sin(time * 2.4) + 1) / 2;
          air = still ? 0 : beat * 0.07;
          stretch = still ? 0 : (beat - 0.5) * 0.04;
        }
      }
      const turn = yaw - body.rotation.y;
      body.rotation.y += Math.atan2(Math.sin(turn), Math.cos(turn)) * Math.min(1, dt * 8);
      body.position.y = air;
      body.rotation.z = lean;
      body.scale.set(HEIGHT_M * (1 - stretch), HEIGHT_M * (1 + stretch), HEIGHT_M * (1 - stretch));
      ringMaterial.color.copy(state === "question" ? amber : state === "failed" ? red : base);
      const pulse = state === "question" && !still ? 1 + ((Math.sin(time * 4) + 1) / 2) * 0.25 : 1;
      ring.scale.setScalar(pulse);
    },
    dispose: () => {
      for (const material of owned) material.dispose();
      ring.geometry.dispose();
      tagTexture.dispose();
    },
  };
}
