import { BufferAttribute, BufferGeometry, Group, type InstancedMesh, type Material } from "three";

import type { WorkshopSite } from "../world/topology";

/**
 * Shared workshop root-group and GPU resource tracker.
 *
 * Positions and orients a workshop root `Group` at its topology `WorkshopSite`
 * and tracks local geometries, materials, and instanced meshes for clean disposal.
 */

export interface WorkshopTracker {
  readonly group: Group;
  trackGeo<T extends BufferGeometry>(geo: T): T;
  trackMat<T extends Material>(mat: T): T;
  trackInstanced<T extends InstancedMesh>(mesh: T, ...rest: InstancedMesh[]): T;
  disposeAll(): void;
}

export function createWorkshopTracker(
  site: WorkshopSite,
  groupName?: string,
): WorkshopTracker {
  const group = new Group();
  group.name = groupName ?? `workshop_${site.id}`;
  group.position.set(site.x, site.y, site.z);
  group.rotation.y = site.yaw;

  const ownedGeos: BufferGeometry[] = [];
  const ownedMats: Material[] = [];
  const ownedInstanced: InstancedMesh[] = [];

  const trackGeo = <T extends BufferGeometry>(geo: T): T => {
    ownedGeos.push(geo);
    return geo;
  };

  const trackMat = <T extends Material>(mat: T): T => {
    ownedMats.push(mat);
    return mat;
  };

  const trackInstanced = <T extends InstancedMesh>(
    mesh: T,
    ...rest: InstancedMesh[]
  ): T => {
    ownedInstanced.push(mesh, ...rest);
    return mesh;
  };

  const disposeAll = (): void => {
    for (const inst of ownedInstanced) inst.dispose();
    for (const geo of ownedGeos) geo.dispose();
    for (const mat of ownedMats) mat.dispose();
    ownedInstanced.length = 0;
    ownedGeos.length = 0;
    ownedMats.length = 0;
  };

  return { group, trackGeo, trackMat, trackInstanced, disposeAll };
}

/** Extracts a non-indexed triangle subset shifted by an optional pivot offset while preserving normals, UVs, and COLOR_0 AO. */
export function extractTriangleSubset(
  src: BufferGeometry,
  triIndices: readonly number[],
  offsetX = 0,
  offsetY = 0,
  offsetZ = 0,
): BufferGeometry {
  const pos = src.getAttribute("position");
  const norm = src.getAttribute("normal");
  const uv = src.getAttribute("uv");
  const col = src.getAttribute("color");
  const count = triIndices.length;
  const positions = new Float32Array(count * 3);
  const normals = norm ? new Float32Array(count * 3) : null;
  const uvs = uv ? new Float32Array(count * 2) : null;
  const cols = col ? new Float32Array(count * 3) : null;
  for (let i = 0; i < count; i += 1) {
    const idx = triIndices[i];
    positions[i * 3] = pos.getX(idx) - offsetX;
    positions[i * 3 + 1] = pos.getY(idx) - offsetY;
    positions[i * 3 + 2] = pos.getZ(idx) - offsetZ;
    if (normals && norm) { normals[i * 3] = norm.getX(idx); normals[i * 3 + 1] = norm.getY(idx); normals[i * 3 + 2] = norm.getZ(idx); }
    if (uvs && uv) { uvs[i * 2] = uv.getX(idx); uvs[i * 2 + 1] = uv.getY(idx); }
    if (cols && col) { cols[i * 3] = col.getX(idx); cols[i * 3 + 1] = col.getY(idx); cols[i * 3 + 2] = col.getZ(idx); }
  }
  const out = new BufferGeometry();
  out.setAttribute("position", new BufferAttribute(positions, 3));
  if (normals) out.setAttribute("normal", new BufferAttribute(normals, 3));
  else out.computeVertexNormals();
  if (uvs) out.setAttribute("uv", new BufferAttribute(uvs, 2));
  if (cols) out.setAttribute("color", new BufferAttribute(cols, 3));
  out.computeBoundingBox();
  out.computeBoundingSphere();
  return out;
}
