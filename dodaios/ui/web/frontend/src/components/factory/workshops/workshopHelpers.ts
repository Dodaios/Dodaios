import { Group, type BufferGeometry, type InstancedMesh, type Material } from "three";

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
