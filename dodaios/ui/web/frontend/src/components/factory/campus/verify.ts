import { Box3, Mesh, Object3D, PerspectiveCamera, Vector3, type Material } from "three";

import { CAMERA_BOUNDS, DISTRICT_ORDER, DISTRICTS, SCENE_BUDGETS } from "./contracts";

/**
 * Wave 1 Automated Geometry, Z-Fighting & Budget Linter.
 *
 * Runs deterministically in Node/Vitest (no browser needed) and inside the
 * runtime verification hook so overlapping coplanar faces, bad depth frustums,
 * overlapping district footprints, or excessive draw calls fail fast before
 * anything ships.
 */

export interface SceneAuditIssue {
  severity: "error" | "warn";
  code: string;
  message: string;
}

export interface SceneAuditReport {
  ok: boolean;
  meshCount: number;
  triangleCount: number;
  materialCount: number;
  coplanarCollisions: number;
  issues: SceneAuditIssue[];
}

export function auditDistrictLayout(): SceneAuditIssue[] {
  const issues: SceneAuditIssue[] = [];
  for (let i = 0; i < DISTRICT_ORDER.length; i += 1) {
    for (let j = i + 1; j < DISTRICT_ORDER.length; j += 1) {
      const a = DISTRICTS[DISTRICT_ORDER[i]];
      const b = DISTRICTS[DISTRICT_ORDER[j]];
      const dist = Math.hypot(a.center.x - b.center.x, a.center.z - b.center.z);
      const minClearance = a.radius + b.radius + 2.0;
      if (dist < minClearance) {
        issues.push({
          severity: "error",
          code: "DISTRICT_OVERLAP",
          message: `Districts '${a.id}' and '${b.id}' overlap or lack clearance (${dist.toFixed(1)}m < ${minClearance.toFixed(1)}m).`,
        });
      }
    }
  }
  return issues;
}

export function auditCameraFrustum(camera: PerspectiveCamera): SceneAuditIssue[] {
  const issues: SceneAuditIssue[] = [];
  if (camera.near < CAMERA_BOUNDS.near - 1e-4) {
    issues.push({
      severity: "error",
      code: "NEAR_PLANE_TOO_SMALL",
      message: `Camera near plane ${camera.near} is below safe threshold ${CAMERA_BOUNDS.near} (risk of depth-buffer Z-fighting).`,
    });
  }
  const ratio = camera.far / Math.max(camera.near, 1e-5);
  if (ratio > 1000) {
    issues.push({
      severity: "error",
      code: "FRUSTUM_RATIO_TOO_HIGH",
      message: `Camera far/near ratio ${ratio.toFixed(0)} exceeds 1000:1 precision limit.`,
    });
  }
  return issues;
}

interface FlatTop {
  name: string;
  y: number;
  minX: number;
  maxX: number;
  minZ: number;
  maxZ: number;
  hasPolygonOffset: boolean;
}

function materialHasPolygonOffset(mat: Material | Material[]): boolean {
  if (Array.isArray(mat)) return mat.some((m) => Boolean(m.polygonOffset));
  return Boolean(mat.polygonOffset);
}

/**
 * Inspects a Three.js scene graph for:
 * 1. Triangle, mesh, and material budgets
 * 2. Coplanar horizontal surface collisions (the #1 source of Z-fighting)
 * 3. Transparent meshes accidentally writing to the depth buffer
 */
export function auditSceneGraph(root: Object3D): SceneAuditReport {
  root.updateMatrixWorld(true);
  const issues: SceneAuditIssue[] = [...auditDistrictLayout()];
  const materials = new Set<Material>();
  let meshCount = 0;
  let triangleCount = 0;
  const tops: FlatTop[] = [];
  const box = new Box3();
  const size = new Vector3();

  root.traverse((obj) => {
    if (!(obj instanceof Mesh) || !obj.visible) return;
    meshCount += 1;
    const geom = obj.geometry;
    if (geom) {
      const index = geom.getIndex();
      const pos = geom.getAttribute("position");
      if (index) triangleCount += Math.floor(index.count / 3);
      else if (pos) triangleCount += Math.floor(pos.count / 3);
    }

    const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
    let isTransparent = false;
    for (const m of mats) {
      if (!m) continue;
      materials.add(m);
      if (m.transparent && m.opacity < 0.98) {
        isTransparent = true;
        if (m.depthWrite && !m.userData?.allowDepthWrite) {
          issues.push({
            severity: "warn",
            code: "TRANSPARENT_DEPTH_WRITE",
            message: `Transparent mesh '${obj.name || "unnamed"}' has depthWrite=true.`,
          });
        }
      }
    }

    // Check horizontal top faces of large static architectural slabs for coplanar Z-fighting.
    if (!isTransparent && obj.userData?.staticSlab) {
      box.setFromObject(obj);
      box.getSize(size);
      if (size.x > 0.5 && size.z > 0.5) {
        tops.push({
          name: obj.name || "slab",
          y: box.max.y,
          minX: box.min.x,
          maxX: box.max.x,
          minZ: box.min.z,
          maxZ: box.max.z,
          hasPolygonOffset: materialHasPolygonOffset(obj.material),
        });
      }
    }
  });

  let coplanarCollisions = 0;
  for (let i = 0; i < tops.length; i += 1) {
    for (let j = i + 1; j < tops.length; j += 1) {
      const a = tops[i];
      const b = tops[j];
      if (a.hasPolygonOffset !== b.hasPolygonOffset) continue;
      const dy = Math.abs(a.y - b.y);
      if (dy >= SCENE_BUDGETS.minCoplanarGapM) continue;
      const overlapX = Math.min(a.maxX, b.maxX) - Math.max(a.minX, b.minX);
      const overlapZ = Math.min(a.maxZ, b.maxZ) - Math.max(a.minZ, b.minZ);
      if (overlapX > 0.15 && overlapZ > 0.15) {
        coplanarCollisions += 1;
        issues.push({
          severity: "error",
          code: "COPLANAR_Z_FIGHT",
          message: `Coplanar slabs '${a.name}' and '${b.name}' overlap at y=${a.y.toFixed(3)}m (gap ${(dy * 1000).toFixed(1)}mm).`,
        });
      }
    }
  }

  if (triangleCount > SCENE_BUDGETS.maxTriangles) {
    issues.push({
      severity: "error",
      code: "TRIANGLE_BUDGET",
      message: `Scene triangles ${triangleCount} exceed budget ${SCENE_BUDGETS.maxTriangles}.`,
    });
  }
  if (meshCount > SCENE_BUDGETS.maxMeshes) {
    issues.push({
      severity: "error",
      code: "MESH_BUDGET",
      message: `Scene mesh count ${meshCount} exceeds budget ${SCENE_BUDGETS.maxMeshes}.`,
    });
  }
  if (materials.size > SCENE_BUDGETS.maxMaterials) {
    issues.push({
      severity: "error",
      code: "MATERIAL_BUDGET",
      message: `Scene material count ${materials.size} exceeds budget ${SCENE_BUDGETS.maxMaterials}.`,
    });
  }

  return {
    ok: issues.every((issue) => issue.severity !== "error"),
    meshCount,
    triangleCount,
    materialCount: materials.size,
    coplanarCollisions,
    issues,
  };
}
