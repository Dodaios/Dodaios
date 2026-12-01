import {
  BoxGeometry, BufferAttribute, BufferGeometry, CatmullRomCurve3, CylinderGeometry, Euler, Group, LatheGeometry, Matrix4, Mesh,
  Quaternion, SphereGeometry, TorusGeometry, TubeGeometry, Vector2, Vector3,
} from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";

import { TEXTURE_TILE_M, type FactoryMaterials, type MaterialKey } from "./materials";

/**
 * Builds a machine out of many small parts and draws it in a few calls.
 *
 * A credible machine is hundreds of plates, bolts, pipes and beams. Each part
 * is added here with its place; `build` then welds all parts of one material
 * into a single mesh and lays the surface texture over it at one scale, so a
 * bolt and a girder show the same grain. A part that moves gets a batch of
 * its own.
 */

const scratchPosition = new Vector3();
const scratchScale = new Vector3(1, 1, 1);
const scratchQuaternion = new Quaternion();
const scratchEuler = new Euler();
const scratchMatrix = new Matrix4();

export type Axis = "x" | "y" | "z";

export class Batch {
  private readonly buckets = new Map<MaterialKey, BufferGeometry[]>();
  private readonly stack: Matrix4[] = [new Matrix4()];

  private get top(): Matrix4 {
    return this.stack[this.stack.length - 1];
  }

  /** Everything added inside `build` sits in a frame moved and turned by these values. */
  within(x: number, y: number, z: number, yaw: number, build: () => void, pitch = 0, roll = 0): void {
    scratchQuaternion.setFromEuler(scratchEuler.set(pitch, yaw, roll, "YXZ"));
    const frame = new Matrix4().compose(scratchPosition.set(x, y, z), scratchQuaternion, scratchScale.set(1, 1, 1));
    this.stack.push(new Matrix4().multiplyMatrices(this.top, frame));
    try {
      build();
    } finally {
      this.stack.pop();
    }
  }

  /** Add a ready geometry at a place; the geometry is consumed. */
  add(material: MaterialKey, geometry: BufferGeometry, x = 0, y = 0, z = 0, rx = 0, ry = 0, rz = 0): void {
    scratchQuaternion.setFromEuler(scratchEuler.set(rx, ry, rz, "YXZ"));
    scratchMatrix.compose(scratchPosition.set(x, y, z), scratchQuaternion, scratchScale.set(1, 1, 1));
    scratchMatrix.premultiply(this.top);
    const plain = geometry.index ? geometry.toNonIndexed() : geometry;
    if (plain !== geometry) geometry.dispose();
    plain.applyMatrix4(scratchMatrix);
    for (const name of Object.keys(plain.attributes)) {
      if (name !== "position" && name !== "normal" && name !== "uv") plain.deleteAttribute(name);
    }
    const bucket = this.buckets.get(material);
    if (bucket) bucket.push(plain);
    else this.buckets.set(material, [plain]);
  }

  box(material: MaterialKey, width: number, height: number, depth: number, x: number, y: number, z: number, rx = 0, ry = 0, rz = 0): void {
    this.add(material, new BoxGeometry(width, height, depth), x, y, z, rx, ry, rz);
  }

  /** A cylinder whose length runs along `axis`. `radiusFar` makes it a cone or a taper. */
  cyl(material: MaterialKey, radius: number, length: number, x: number, y: number, z: number, axis: Axis = "y", sides = 14, radiusFar = radius): void {
    const geometry = new CylinderGeometry(radiusFar, radius, length, sides);
    this.add(material, geometry, x, y, z, axis === "z" ? Math.PI / 2 : 0, 0, axis === "x" ? Math.PI / 2 : 0);
  }

  sphere(material: MaterialKey, radius: number, x: number, y: number, z: number, detail = 10): void {
    this.add(material, new SphereGeometry(radius, detail, Math.max(6, detail - 2)), x, y, z);
  }

  /** A ring (flange, wheel rim, coil) lying in the plane across `axis`. */
  ring(material: MaterialKey, radius: number, thickness: number, x: number, y: number, z: number, axis: Axis = "y", sides = 18): void {
    const geometry = new TorusGeometry(radius, thickness, 8, sides);
    this.add(material, geometry, x, y, z, axis === "y" ? Math.PI / 2 : 0, axis === "x" ? Math.PI / 2 : 0, 0);
  }

  /** A turned part: `profile` is radius against height, swept around the vertical. */
  lathe(material: MaterialKey, profile: readonly (readonly [number, number])[], x: number, y: number, z: number, sides = 20, rx = 0, rz = 0): void {
    const points = profile.map(([radius, height]) => new Vector2(radius, height));
    this.add(material, new LatheGeometry(points, sides), x, y, z, rx, 0, rz);
  }

  /** A pipe through the given points, with a flange ring at each end. */
  pipe(material: MaterialKey, points: readonly (readonly [number, number, number])[], radius: number, flanges = true): void {
    if (points.length < 2) return;
    const path = points.map(([px, py, pz]) => new Vector3(px, py, pz));
    const curve = new CatmullRomCurve3(path, false, "catmullrom", 0.08);
    this.add(material, new TubeGeometry(curve, Math.max(8, points.length * 10), radius, 9, false));
    if (!flanges) return;
    for (const [end, next] of [[path[0], path[1]], [path[path.length - 1], path[path.length - 2]]] as const) {
      const along = next.clone().sub(end).normalize();
      const turn = new Quaternion().setFromUnitVectors(new Vector3(0, 1, 0), along);
      const flange = new CylinderGeometry(radius * 1.55, radius * 1.55, radius * 0.5, 12);
      flange.applyQuaternion(turn);
      this.add(material, flange, end.x + along.x * radius * 0.25, end.y + along.y * radius * 0.25, end.z + along.z * radius * 0.25);
    }
  }

  /** A row of bolt heads from one point to another. */
  bolts(material: MaterialKey, from: readonly [number, number, number], to: readonly [number, number, number], count: number, size = 0.035, axis: Axis = "z", length = size * 0.9): void {
    for (let index = 0; index < count; index += 1) {
      const t = count === 1 ? 0.5 : index / (count - 1);
      this.cyl(material, size, length, from[0] + (to[0] - from[0]) * t, from[1] + (to[1] - from[1]) * t, from[2] + (to[2] - from[2]) * t, axis, 6);
    }
  }

  /** Weld the parts: one mesh per material, parented to a new group. */
  build(materials: FactoryMaterials, name = ""): Group {
    const group = new Group();
    group.name = name;
    for (const [key, parts] of this.buckets) {
      const merged = mergeGeometries(parts, false);
      for (const part of parts) part.dispose();
      if (!merged) continue;
      projectTexture(merged, key === "belt" || key === "grate" || key === "hazard" ? 1 : TEXTURE_TILE_M);
      merged.computeBoundingBox();
      merged.computeBoundingSphere();
      const mesh = new Mesh(merged, materials.solid[key]);
      mesh.name = `${name}:${key}`;
      mesh.matrixAutoUpdate = false;
      group.add(mesh);
    }
    this.buckets.clear();
    return group;
  }
}

/**
 * Lay the texture over a welded mesh by its own position: each face takes the
 * two axes it lies across. One texel density for every part, no seams to tune.
 */
export function projectTexture(geometry: BufferGeometry, tileM: number): void {
  const position = geometry.getAttribute("position");
  const normal = geometry.getAttribute("normal");
  const uv = new Float32Array(position.count * 2);
  for (let index = 0; index < position.count; index += 1) {
    const nx = Math.abs(normal.getX(index));
    const ny = Math.abs(normal.getY(index));
    const nz = Math.abs(normal.getZ(index));
    let u: number;
    let v: number;
    if (ny >= nx && ny >= nz) {
      u = position.getX(index);
      v = position.getZ(index);
    } else if (nx >= nz) {
      u = position.getZ(index);
      v = position.getY(index);
    } else {
      u = position.getX(index);
      v = position.getY(index);
    }
    uv[index * 2] = u / tileM;
    uv[index * 2 + 1] = v / tileM;
  }
  geometry.setAttribute("uv", new BufferAttribute(uv, 2));
}

/** Free every geometry under an object; materials are shared and stay. */
export function disposeGeometries(root: Group): void {
  root.traverse((node) => {
    const mesh = node as Mesh;
    if (mesh.isMesh) mesh.geometry.dispose();
  });
}
