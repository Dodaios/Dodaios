import {
  BoxGeometry,
  BufferGeometry,
  CylinderGeometry,
  DodecahedronGeometry,
  Group,
  IcosahedronGeometry,
  Mesh,
  SphereGeometry,
  type Material,
} from "three";

import type { DistrictId } from "./contracts";
import type { CampusMaterials } from "./materials";

export interface BuildContext {
  materials: CampusMaterials;
  trackGeo: <T extends BufferGeometry>(g: T) => T;
  trackMat: <T extends Material>(m: T) => T;
}

export function makeCylinderSlab(
  ctx: BuildContext,
  name: string,
  radius: number,
  bottomY: number,
  topY: number,
  material: Material,
  segments = 48,
): Mesh {
  const height = topY - bottomY;
  const geo = ctx.trackGeo(new CylinderGeometry(radius, radius * 1.015, height, segments));
  const mesh = new Mesh(geo, material);
  mesh.name = name;
  mesh.position.y = bottomY + height * 0.5;
  mesh.receiveShadow = true;
  mesh.castShadow = false;
  mesh.userData.staticSlab = true;
  return mesh;
}

export function addBox(
  parent: Group,
  ctx: BuildContext,
  w: number,
  h: number,
  d: number,
  x: number,
  y: number,
  z: number,
  material: Material,
  opts?: {
    name?: string;
    cast?: boolean;
    receive?: boolean;
    staticSlab?: boolean;
    rotX?: number;
    rotY?: number;
    rotZ?: number;
  },
): Mesh {
  const geo = ctx.trackGeo(new BoxGeometry(w, h, d));
  const mesh = new Mesh(geo, material);
  if (opts?.name) mesh.name = opts.name;
  mesh.position.set(x, y, z);
  if (opts?.rotX) mesh.rotation.x = opts.rotX;
  if (opts?.rotY) mesh.rotation.y = opts.rotY;
  if (opts?.rotZ) mesh.rotation.z = opts.rotZ;
  mesh.castShadow = opts?.cast ?? true;
  mesh.receiveShadow = opts?.receive ?? true;
  if (opts?.staticSlab) mesh.userData.staticSlab = true;
  parent.add(mesh);
  return mesh;
}

/**
 * Adds a crisp two-step stone entrance stairway with brass side bollards at
 * a district's plaza-facing dock approach (`STRATA.plazaWalkY` -> `deckY`).
 */
export function addDistrictEntranceStairs(
  parent: Group,
  ctx: BuildContext,
  id: DistrictId,
  radius: number,
  yawToPlaza: number,
): void {
  const stairs = new Group();
  stairs.name = `stairs-${id}`;
  stairs.rotation.y = yawToPlaza;

  // Step 1: top at 0.30m (0.16m above plaza 0.14m)
  addBox(stairs, ctx, 5.2, 0.22, 0.95, 0, 0.19, radius + 1.12, ctx.materials.plazaTile, {
    name: `step-low-${id}`,
    cast: false,
    receive: true,
    staticSlab: true,
  });
  // Step 2: top at 0.46m (0.16m below deck 0.62m)
  addBox(stairs, ctx, 5.2, 0.36, 0.95, 0, 0.28, radius + 0.36, ctx.materials.plazaTile, {
    name: `step-high-${id}`,
    cast: false,
    receive: true,
    staticSlab: true,
  });

  const bollardGeo = ctx.trackGeo(new CylinderGeometry(0.14, 0.17, 0.92, 8));
  const capGeo = ctx.trackGeo(new SphereGeometry(0.14, 8, 6));
  for (const side of [-2.75, 2.75]) {
    const b = new Mesh(bollardGeo, ctx.materials.brass);
    b.position.set(side, 0.6, radius + 1.1);
    b.castShadow = true;
    stairs.add(b);

    const cap = new Mesh(capGeo, ctx.materials.lampWarm);
    cap.position.set(side, 1.08, radius + 1.1);
    stairs.add(cap);
  }

  parent.add(stairs);
}

export function addPottedOrnamentalTree(
  parent: Group,
  ctx: BuildContext,
  x: number,
  baseY: number,
  z: number,
  scale = 0.72,
): void {
  const tree = new Group();
  tree.position.set(x, baseY, z);

  const pot = new Mesh(ctx.trackGeo(new CylinderGeometry(0.68 * scale, 0.52 * scale, 0.52 * scale, 8)), ctx.materials.terracotta);
  pot.position.y = 0.26 * scale;
  pot.castShadow = true;
  pot.receiveShadow = true;
  tree.add(pot);

  const trunk = new Mesh(ctx.trackGeo(new CylinderGeometry(0.1 * scale, 0.16 * scale, 1.5 * scale, 6)), ctx.materials.copper);
  trunk.position.y = 1.15 * scale;
  trunk.castShadow = true;
  tree.add(trunk);

  const f1 = new Mesh(ctx.trackGeo(new DodecahedronGeometry(0.95 * scale, 0)), ctx.materials.foliageDark);
  f1.position.set(0.12 * scale, 2.05 * scale, 0);
  f1.castShadow = true;
  tree.add(f1);

  const f2 = new Mesh(ctx.trackGeo(new IcosahedronGeometry(0.75 * scale, 0)), ctx.materials.foliageLight);
  f2.position.set(-0.14 * scale, 2.75 * scale, 0.1 * scale);
  f2.castShadow = true;
  tree.add(f2);

  parent.add(tree);
}
