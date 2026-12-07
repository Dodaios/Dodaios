import {
  BoxGeometry,
  CylinderGeometry,
  Group,
  InstancedMesh,
  Matrix4,
  Quaternion,
  Vector3,
  type BufferGeometry,
  type Material,
} from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";

/**
 * Shared procedural mesh-building and instancing helpers for subterranean
 * megastructure world modules (`chasm.ts`, `railNetwork.ts`).
 */

const UP_AXIS = new Vector3(0, 1, 0);
const TEMP_POS = new Vector3();
const TEMP_QUAT = new Quaternion();
const TEMP_SCALE = new Vector3();
const TEMP_MAT = new Matrix4();

/** Composes a TRS matrix with yaw around +Y and uniform or per-axis scale. */
export function composeMat(
  x: number,
  y: number,
  z: number,
  yaw = 0,
  sx = 1,
  sy = sx,
  sz = sx,
): Matrix4 {
  return new Matrix4().compose(
    new Vector3(x, y, z),
    new Quaternion().setFromAxisAngle(UP_AXIS, yaw),
    new Vector3(sx, sy, sz),
  );
}

/** Converts geometry to non-indexed with position, normal, and uv attributes only. */
export function normalizeGeometry(
  source: BufferGeometry,
  matrix?: Matrix4,
): BufferGeometry {
  const plain = source.index ? source.toNonIndexed() : source.clone();
  if (matrix) plain.applyMatrix4(matrix);
  if (!plain.getAttribute("normal")) plain.computeVertexNormals();
  for (const attr of Object.keys(plain.attributes)) {
    if (attr !== "position" && attr !== "normal" && attr !== "uv") {
      plain.deleteAttribute(attr);
    }
  }
  return plain;
}

/** Appends a transformed box geometry into a merge bucket and disposes the temporary box. */
export function pushBox(
  bucket: BufferGeometry[],
  w: number,
  h: number,
  d: number,
  x: number,
  y: number,
  z: number,
  yaw = 0,
): void {
  const geo = new BoxGeometry(w, h, d);
  TEMP_QUAT.setFromAxisAngle(UP_AXIS, yaw);
  TEMP_MAT.compose(TEMP_POS.set(x, y, z), TEMP_QUAT, TEMP_SCALE.set(1, 1, 1));
  bucket.push(normalizeGeometry(geo, TEMP_MAT));
  geo.dispose();
}

/** Appends a translated cylinder geometry into a merge bucket and disposes the temporary cylinder. */
export function pushCylinder(
  bucket: BufferGeometry[],
  radius: number,
  height: number,
  radialSegments: number,
  x: number,
  y: number,
  z: number,
): void {
  const geo = new CylinderGeometry(radius, radius, height, radialSegments, 1, false);
  TEMP_MAT.makeTranslation(x, y, z);
  bucket.push(normalizeGeometry(geo, TEMP_MAT));
  geo.dispose();
}

/** Merges a bucket of normalized geometries into one draw call and disposes all source parts. */
export function mergeBucket(parts: BufferGeometry[]): BufferGeometry | null {
  if (parts.length === 0) return null;
  const merged = mergeGeometries(parts, false);
  for (const part of parts) part.dispose();
  if (!merged) return null;
  merged.computeBoundingBox();
  merged.computeBoundingSphere();
  return merged;
}

/** Creates, populates, registers, and attaches an `InstancedMesh` to a parent group. */
export function addInstanced(
  name: string,
  geo: BufferGeometry,
  mat: Material,
  matrices: readonly Matrix4[],
  parent: Group,
  ownedGeometries: BufferGeometry[],
  ownedMaterials: Material[],
  ownedInstanced: InstancedMesh[],
): void {
  ownedGeometries.push(geo);
  ownedMaterials.push(mat);
  const inst = new InstancedMesh(geo, mat, matrices.length);
  inst.name = name;
  for (let i = 0; i < matrices.length; i += 1) inst.setMatrixAt(i, matrices[i]);
  inst.instanceMatrix.needsUpdate = true;
  inst.computeBoundingBox();
  inst.computeBoundingSphere();
  ownedInstanced.push(inst);
  parent.add(inst);
}
