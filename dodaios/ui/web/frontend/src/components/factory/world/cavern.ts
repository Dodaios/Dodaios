import {
  AdditiveBlending, BackSide, BufferAttribute, BufferGeometry, CircleGeometry, Color, CylinderGeometry, Group, Mesh, MeshBasicMaterial,
  PlaneGeometry, Points, ShaderMaterial, Sprite, SpriteMaterial,
} from "three";

import { Batch } from "./batch";
import { FOUNDRY_Y, ROOF_Y, SHAFT_RADIUS } from "./layout";
import { glowSheetMaterial, TEXTURE_TILE_M, type FactoryMaterials } from "./materials";
import { ibeam, rod, strut, truss } from "./parts";
import { seeded } from "./textures";
import type { Frame } from "./walk";

/**
 * The shaft itself: rock, the molten pool far below, haze in layers, and the
 * idle bulk of the works (hanging machine bodies, ring girders, pipe runs).
 *
 * Nothing built here carries cargo or shows an order. It is scenery, drawn
 * darker than the lines, so a workpiece seen on a belt is always a real one.
 */

export interface Cavern {
  group: Group;
  update: (time: number, still: boolean) => void;
  dispose: () => void;
}

/** A line's footprint, for keeping scenery out of its way. */
interface Keepout {
  frame: Frame;
}

function inKeepout(keepouts: readonly Keepout[], x: number, y: number, z: number, margin: number): boolean {
  for (const { frame } of keepouts) {
    const dx = x - frame.x;
    const dz = z - frame.z;
    const lx = dx * Math.cos(frame.yaw) - dz * Math.sin(frame.yaw);
    const lz = dx * Math.sin(frame.yaw) + dz * Math.cos(frame.yaw);
    if (lx > -14 - margin && lx < 80 + margin && Math.abs(lz) < 10 + margin && y > frame.y - 6 - margin && y < frame.y + 21 + margin) return true;
  }
  return false;
}

/** The rock wall: a tall drum pushed in and out by slow bulges and by ledges of strata. */
function buildRock(materials: FactoryMaterials): Mesh {
  const height = ROOF_Y - FOUNDRY_Y + 30;
  const around = 96;
  const up = 60;
  const geometry = new CylinderGeometry(SHAFT_RADIUS, SHAFT_RADIUS, height, around, up, true);
  const position = geometry.getAttribute("position");
  const uv = geometry.getAttribute("uv") as BufferAttribute;
  for (let index = 0; index < position.count; index += 1) {
    const x = position.getX(index);
    const y = position.getY(index);
    const z = position.getZ(index);
    const angle = Math.atan2(z, x);
    const bulge = Math.sin(angle * 3 + y * 0.021) * 5 + Math.sin(angle * 7 - y * 0.05) * 2.6 + Math.sin(angle * 13 + y * 0.11) * 1.3;
    const strata = Math.round(Math.sin(y * 0.16 + Math.sin(angle * 2) * 1.5) * 1.4) * 1.5;
    const radius = SHAFT_RADIUS + bulge + strata;
    position.setX(index, Math.cos(angle) * radius);
    position.setZ(index, Math.sin(angle) * radius);
    uv.setXY(index, (angle * SHAFT_RADIUS) / (TEXTURE_TILE_M * 6), y / (TEXTURE_TILE_M * 6));
  }
  geometry.computeVertexNormals();
  geometry.translate(0, (ROOF_Y + FOUNDRY_Y) / 2 - 5, 0);
  const material = materials.solid.rock.clone();
  material.side = BackSide;
  const mesh = new Mesh(geometry, material);
  mesh.name = "rock";
  mesh.matrixAutoUpdate = false;
  return mesh;
}

/** One hanging machine body: a ribbed core with tanks, ducts and a lit underside. */
function buildHulk(batch: Batch, random: () => number, x: number, y: number, z: number, lamps: [number, number, number][]): void {
  const width = 11 + random() * 6;
  const depth = 9 + random() * 5;
  const height = 9 + random() * 7;
  batch.within(x, y, z, random() * Math.PI, () => {
    batch.box("iron", width, height, depth, 0, 0, 0);
    // Ribs and a belt of bolted plate around the core.
    for (let rib = 0; rib <= 6; rib += 1) {
      const rx = -width / 2 + (width * rib) / 6;
      batch.box("bronzeDark", 0.35, height + 0.5, depth + 0.5, rx, 0, 0);
    }
    batch.box("bronze", width + 0.7, 1.1, depth + 0.7, 0, height * 0.18, 0);
    batch.box("bronzeDark", width + 0.9, 0.5, depth + 0.9, 0, -height * 0.3, 0);
    // Tanks on the flanks, capped and strapped.
    const tanks = 2 + Math.floor(random() * 3);
    for (let tank = 0; tank < tanks; tank += 1) {
      const side = tank % 2 === 0 ? 1 : -1;
      const tz = -depth / 2 + 2 + ((depth - 4) * (tank + 0.5)) / tanks;
      const radius = 1.2 + random() * 0.9;
      const tall = height * (0.5 + random() * 0.4);
      const tx = side * (width / 2 + radius * 0.75);
      batch.cyl("bronze", radius, tall, tx, 0, tz, "y", 16);
      batch.sphere("bronze", radius, tx, tall / 2, tz, 12);
      batch.sphere("rust", radius, tx, -tall / 2, tz, 12);
      for (const band of [-0.3, 0.1, 0.38]) batch.ring("iron", radius + 0.04, 0.07, tx, tall * band, tz, "y", 16);
    }
    // Ducts that leave the top and run up into the dark.
    for (let duct = 0; duct < 3; duct += 1) {
      const dx = -width / 3 + (width / 3) * duct;
      const dz = (random() - 0.5) * depth * 0.5;
      batch.pipe("bronzeDark", [[dx, height / 2, dz], [dx, height / 2 + 6, dz], [dx + 3, height / 2 + 12, dz + 2], [dx + 3, height / 2 + 40, dz + 2]], 0.7, false);
    }
    // A service walk and the hot, lit underside.
    batch.box("grate", width + 3.4, 0.05, depth + 3.4, 0, -height / 2 + 0.6, 0);
    batch.box("iron", width - 1.5, 0.5, depth - 1.5, 0, -height / 2 - 0.25, 0);
    for (let vent = 0; vent < 3; vent += 1) {
      const vx = -width / 3 + (width / 3) * vent;
      batch.box("molten", 1.6, 0.08, depth * 0.5, vx, -height / 2 - 0.53, 0);
      batch.box("iron", 1.9, 0.18, depth * 0.5 + 0.3, vx, -height / 2 - 0.45, 0);
    }
    for (const [lx, lz] of [[-1, -1], [1, -1], [-1, 1], [1, 1]] as const) {
      batch.sphere("lamp", 0.16, lx * (width / 2 + 1.5), -height / 2 + 1.9, lz * (depth / 2 + 1.5), 6);
      rod(batch, "iron", [lx * (width / 2 + 1.5), -height / 2 + 0.6, lz * (depth / 2 + 1.5)], [lx * (width / 2 + 1.5), -height / 2 + 1.8, lz * (depth / 2 + 1.5)], 0.03, 5);
      // Hangers up to the roof.
      rod(batch, "iron", [lx * width * 0.42, height / 2, lz * depth * 0.42], [lx * width * 0.42, height / 2 + 70, lz * depth * 0.42], 0.16, 6);
    }
  });
  lamps.push([x, y - height / 2 - 1.4, z]);
}

/** Ring girders around the wall, the buttresses between them, and pipe runs. */
function buildWallWorks(batch: Batch): void {
  const radius = SHAFT_RADIUS - 6;
  const segments = 20;
  for (let level = ROOF_Y - 26; level > FOUNDRY_Y + 20; level -= 48) {
    for (let segment = 0; segment < segments; segment += 1) {
      const a0 = (segment / segments) * Math.PI * 2;
      const a1 = ((segment + 1) / segments) * Math.PI * 2;
      truss(batch, "bronzeDark", [Math.cos(a0) * radius, level, Math.sin(a0) * radius], [Math.cos(a1) * radius, level, Math.sin(a1) * radius], 3.2, 0.5);
    }
  }
  const buttresses = 10;
  for (let buttress = 0; buttress < buttresses; buttress += 1) {
    const angle = (buttress / buttresses) * Math.PI * 2 + 0.31;
    const x = Math.cos(angle) * (SHAFT_RADIUS - 3);
    const z = Math.sin(angle) * (SHAFT_RADIUS - 3);
    batch.within(x, 0, z, -angle, () => {
      batch.box("bronzeDark", 2.6, ROOF_Y - FOUNDRY_Y, 2.2, 0, (ROOF_Y + FOUNDRY_Y) / 2, 0);
      for (let rib = FOUNDRY_Y + 8; rib < ROOF_Y; rib += 12) batch.box("bronze", 3.2, 0.7, 2.8, 0, rib, 0);
      // A pipe bundle climbs beside each buttress, with a glowing sight ring now and then.
      for (const [offset, size] of [[2.4, 0.75], [3.9, 0.5], [-2.6, 0.95]] as const) {
        batch.cyl("iron", size, ROOF_Y - FOUNDRY_Y, 0.3, (ROOF_Y + FOUNDRY_Y) / 2, offset, "y", 10);
        for (let ring = FOUNDRY_Y + 14; ring < ROOF_Y; ring += 19) batch.ring("bronze", size + 0.08, 0.1, 0.3, ring, offset, "y", 10);
      }
      for (let port = FOUNDRY_Y + 30; port < ROOF_Y - 20; port += 37) {
        batch.box("iron", 0.5, 3.4, 2.2, -1.5, port, 0);
        batch.box("molten", 0.1, 2.6, 1.4, -1.78, port, 0);
      }
    });
  }
}

/** Idle conveyor bridges between the wall and the hanging bodies: dark, empty belts. */
function buildIdleBridges(batch: Batch, random: () => number, keepouts: readonly Keepout[]): void {
  let placed = 0;
  for (let attempt = 0; attempt < 60 && placed < 7; attempt += 1) {
    const angle = random() * Math.PI * 2;
    const y0 = -150 + random() * 200;
    const drop = 10 + random() * 16;
    const from: [number, number, number] = [Math.cos(angle) * 14, y0 + drop, Math.sin(angle) * 14];
    const to: [number, number, number] = [Math.cos(angle) * (SHAFT_RADIUS - 8), y0, Math.sin(angle) * (SHAFT_RADIUS - 8)];
    let clear = true;
    for (let sample = 0; sample <= 10 && clear; sample += 1) {
      const t = sample / 10;
      clear = !inKeepout(keepouts, from[0] + (to[0] - from[0]) * t, from[1] + (to[1] - from[1]) * t, from[2] + (to[2] - from[2]) * t, 5);
    }
    if (!clear) continue;
    placed += 1;
    for (const side of [-0.9, 0.9]) {
      const nx = -Math.sin(angle) * side;
      const nz = Math.cos(angle) * side;
      truss(batch, "bronzeDark", [from[0] + nx, from[1], from[2] + nz], [to[0] + nx, to[1], to[2] + nz], 1.8, 0.24);
    }
    strut(batch, "iron", [from[0], from[1] + 0.12, from[2]], [to[0], to[1] + 0.12, to[2]], 0.1, 1.5);
    ibeam(batch, "bronzeDark", [from[0], from[1] - 1.8, from[2]], [to[0], to[1] - 1.8, to[2]], 0.5, 1.9);
  }
}

const EMBER_VERTEX = `
uniform float uTime;
attribute float aSpeed;
attribute float aPhase;
varying float vHeat;
void main() {
  vec3 p = position;
  float range = ${(ROOF_Y - FOUNDRY_Y - 30).toFixed(1)};
  p.y = ${FOUNDRY_Y.toFixed(1)} + mod(position.y + uTime * aSpeed, range);
  p.x += sin(uTime * 0.31 + aPhase * 6.28) * 2.4;
  p.z += cos(uTime * 0.23 + aPhase * 4.1) * 2.4;
  vHeat = 1.0 - (p.y - ${FOUNDRY_Y.toFixed(1)}) / range;
  vec4 view = modelViewMatrix * vec4(p, 1.0);
  gl_PointSize = (40.0 + 140.0 * vHeat) / max(1.0, -view.z);
  gl_Position = projectionMatrix * view;
}`;

const EMBER_FRAGMENT = `
varying float vHeat;
void main() {
  float d = length(gl_PointCoord - 0.5);
  if (d > 0.5) discard;
  float glow = smoothstep(0.5, 0.0, d);
  gl_FragColor = vec4(vec3(2.4, 0.9 + vHeat * 0.6, 0.25) * glow, glow * (0.25 + vHeat * 0.75));
}`;

function buildEmbers(count: number): { points: Points; material: ShaderMaterial } {
  const random = seeded(909);
  const position = new Float32Array(count * 3);
  const speed = new Float32Array(count);
  const phase = new Float32Array(count);
  for (let index = 0; index < count; index += 1) {
    const radius = Math.sqrt(random()) * (SHAFT_RADIUS - 12);
    const angle = random() * Math.PI * 2;
    position[index * 3] = Math.cos(angle) * radius;
    position[index * 3 + 1] = random() * (ROOF_Y - FOUNDRY_Y);
    position[index * 3 + 2] = Math.sin(angle) * radius;
    speed[index] = 1.2 + random() * 3.2;
    phase[index] = random();
  }
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(position, 3));
  geometry.setAttribute("aSpeed", new BufferAttribute(speed, 1));
  geometry.setAttribute("aPhase", new BufferAttribute(phase, 1));
  const material = new ShaderMaterial({
    uniforms: { uTime: { value: 0 } },
    vertexShader: EMBER_VERTEX,
    fragmentShader: EMBER_FRAGMENT,
    transparent: true,
    depthWrite: false,
    blending: AdditiveBlending,
  });
  const points = new Points(geometry, material);
  points.frustumCulled = false;
  points.name = "embers";
  return { points, material };
}

export interface CavernOptions {
  materials: FactoryMaterials;
  lineFrames: readonly Frame[];
  /** How much scenery: 0 is the reduced mode. */
  detail: 0 | 1 | 2;
}

export function buildCavern({ materials, lineFrames, detail }: CavernOptions): Cavern {
  const group = new Group();
  group.name = "cavern";
  const keepouts = lineFrames.map((frame) => ({ frame }));
  const random = seeded(4242);

  group.add(buildRock(materials));

  const batch = new Batch();
  buildWallWorks(batch);
  // The spine of hanging bodies down the shaft's axis, where no line reaches.
  const flashSpots: [number, number, number][] = [];
  const hulks = detail === 0 ? 4 : 7;
  for (let hulk = 0; hulk < hulks; hulk += 1) {
    const y = 44 - hulk * (detail === 0 ? 52 : 31) + (random() - 0.5) * 6;
    const reach = 4 + random() * 9;
    const angle = random() * Math.PI * 2;
    buildHulk(batch, random, Math.cos(angle) * reach, y, Math.sin(angle) * reach, flashSpots);
  }
  if (detail > 0) buildIdleBridges(batch, random, keepouts);
  const scenery = batch.build(materials, "cavern-works");
  group.add(scenery);

  // The pool: molten metal across the whole floor, and its glow on the haze above.
  const poolTexture = materials.moltenTexture.clone();
  poolTexture.repeat.set(9, 9);
  poolTexture.needsUpdate = true;
  const pool = new Mesh(new CircleGeometry(SHAFT_RADIUS + 12, 48), new MeshBasicMaterial({ map: poolTexture, color: new Color(3, 1.5, 0.7), toneMapped: false, fog: false }));
  pool.rotation.x = -Math.PI / 2;
  pool.position.y = FOUNDRY_Y;
  group.add(pool);

  const sheets: Mesh[] = [];
  const sheetLevels = detail === 0 ? [-70, -140] : [-28, -62, -98, -132, -162];
  sheetLevels.forEach((level, index) => {
    const heat = (level - FOUNDRY_Y) / -FOUNDRY_Y;
    const colour = new Color().setRGB(1, 0.2 + (1 - heat) * 0.32, 0.06 + (1 - heat) * 0.1);
    const sheet = new Mesh(
      new PlaneGeometry(SHAFT_RADIUS * 2.1, SHAFT_RADIUS * 2.1),
      glowSheetMaterial(materials.hazeTextures[index % materials.hazeTextures.length], `#${colour.getHexString()}`, 0.2 + (1 - heat) * 0.42),
    );
    sheet.rotation.x = -Math.PI / 2;
    sheet.position.y = level;
    sheet.renderOrder = 2;
    sheets.push(sheet);
    group.add(sheet);
  });

  // Welding flashes on the hanging bodies: brief, local, far apart.
  const flashes: { sprite: Sprite; phase: number; period: number }[] = [];
  const flashMaterial = new SpriteMaterial({ map: materials.glowTexture, color: new Color(1.8, 2.2, 3.4), transparent: true, depthWrite: false, blending: AdditiveBlending, toneMapped: false });
  for (const [x, y, z] of flashSpots) {
    const sprite = new Sprite(flashMaterial.clone());
    sprite.position.set(x + (random() - 0.5) * 9, y + 3 + random() * 6, z + (random() - 0.5) * 9);
    sprite.scale.setScalar(0.01);
    flashes.push({ sprite, phase: random() * 20, period: 6 + random() * 9 });
    group.add(sprite);
  }

  const embers = buildEmbers(detail === 0 ? 260 : detail === 1 ? 700 : 1300);
  group.add(embers.points);

  // The roof: lost in the dark, but it closes the view up.
  const roof = new Mesh(new CircleGeometry(SHAFT_RADIUS + 14, 40), new MeshBasicMaterial({ color: "#070403" }));
  roof.rotation.x = Math.PI / 2;
  roof.position.y = ROOF_Y;
  group.add(roof);

  return {
    group,
    update(time, still) {
      const drift = still ? 0 : time;
      poolTexture.offset.set(drift * 0.004, drift * 0.0027);
      sheets.forEach((sheet, index) => { sheet.rotation.z = drift * (index % 2 === 0 ? 0.006 : -0.004) + index; });
      embers.material.uniforms.uTime.value = drift;
      for (const flash of flashes) {
        const cycle = (time + flash.phase) % flash.period;
        const burst = !still && cycle < 1.1;
        const flicker = burst ? 0.5 + 0.5 * Math.sin(time * 71 + flash.phase * 13) * Math.sin(time * 37) : 0;
        flash.sprite.scale.setScalar(burst ? 3 + flicker * 6 : 0.01);
      }
    },
    dispose() {
      group.traverse((node) => {
        const mesh = node as Mesh;
        if (mesh.geometry) mesh.geometry.dispose();
      });
      poolTexture.dispose();
      flashMaterial.dispose();
      embers.material.dispose();
    },
  };
}
