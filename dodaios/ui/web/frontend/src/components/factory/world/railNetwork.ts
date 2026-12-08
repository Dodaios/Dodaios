import {
  BoxGeometry, CatmullRomCurve3, Color, CylinderGeometry, Group, InstancedMesh,
  Matrix4, Mesh, MeshStandardMaterial, SphereGeometry, Vector3,
  type BufferGeometry, type Material,
} from "three";

import { SPECIALIST_WORKSHOP_IDS, type SpecialistWorkshopId } from "../data/workshopRouter";
import type { GlbKit } from "./glbKit";
import { addInstanced, composeMat, mergeBucket, pushBox } from "./meshBuildUtils";
import {
  BRIDGE_DEPTH_M, LEVEL_CROSSING_OUTER_R, buildViaductCurve, HUB_DOCK_RADIUS, HUB_DOCK_Y, TRUNK_ANGLES_DEG, WORKSHOP_SITES, type TrunkIndex, walkwayAbove,
} from "./topology";

/**
 * Converging 9-Branch Elevated Iron Rail Viaduct Network & 4 W10 Radial Trunk
 * Docking Aprons (F055).
 *
 * Samples every specialist workshop viaduct `buildViaductCurve(id)` end-to-end
 * from its workshop output bay (`t = 0.0`) straight into W10's 4 radial trunk
 * docking aprons (`R = 12.8 m, Y = 0.25 m, t = 1.0`). Each segment computes
 * exact chord length `segLen = |p(t_{i+1}) - p(t_i)|` and local X scale
 * `segLen / 10.0` so adjacent `rail_viaduct.glb` spans meet seamlessly with
 * zero gap, zero floating stub, and zero overhang.
 *
 * Draw-call budget: strictly <= 12 draw calls (9 instanced GLB + 2 merged
 * structural steel/brass meshes + 1 instanced beacon lamp mesh).
 */

export interface RailNetwork {
  group: Group;
  curves: Record<SpecialistWorkshopId, CatmullRomCurve3>;
  lampSpots: Vector3[];
  dispose(): void;
}

/** Native local bounds of `rail_viaduct.glb` (10.0 m along X, rail crown top Y = 1.462 m). */
const VIADUCT_NATIVE_LEN = 10.0;
const VIADUCT_RAIL_TOP_Y = 1.462;
/** Vertical separation (>= 0.015 m) between branches converging onto the same trunk dock. */
const TRUNK_BRANCH_STEP_Y = 0.018;
const DOCK_APRON_RADIUS = HUB_DOCK_RADIUS + 0.2;
const ABYSS_FLOOR_Y = -52.5;
/** Half the pier footprint's diagonal plus a shoulder: how close to a walkway a pier may stand. */
const PIER_WALK_PAD_M = 1.6;
const DEG_TO_RAD = Math.PI / 180;
const TRUNK_INDICES: readonly TrunkIndex[] = [0, 1, 2, 3];

const WORLD_UP = new Vector3(0, 1, 0);
const TEMP_X = new Vector3();
const TEMP_Y = new Vector3();
const TEMP_Z = new Vector3();

/** Composes an oriented viaduct matrix placing local `(0, VIADUCT_RAIL_TOP_Y, 0)` on `railCenter`. */
function buildSpanMatrix(
  railCenter: Vector3, tangent: Vector3, spanLength: number, scaleZ = 1.0,
): { matrix: Matrix4; undersideOrigin: Vector3; up: Vector3; right: Vector3 } {
  TEMP_X.copy(tangent).normalize();
  TEMP_Z.crossVectors(TEMP_X, WORLD_UP);
  if (TEMP_Z.lengthSq() < 1e-6) TEMP_Z.set(0, 0, 1);
  else TEMP_Z.normalize();
  TEMP_Y.crossVectors(TEMP_Z, TEMP_X).normalize();

  const up = TEMP_Y.clone();
  const right = TEMP_Z.clone();
  const undersideOrigin = railCenter.clone().addScaledVector(up, -VIADUCT_RAIL_TOP_Y);
  const basis = new Matrix4().makeBasis(TEMP_X, TEMP_Y, TEMP_Z);
  const scaleMat = new Matrix4().makeScale(spanLength / VIADUCT_NATIVE_LEN, 1.0, scaleZ);
  const matrix = new Matrix4().makeTranslation(undersideOrigin.x, undersideOrigin.y, undersideOrigin.z);
  matrix.multiply(basis).multiply(scaleMat);
  return { matrix, undersideOrigin, up, right };
}

function pushTrestlePier(
  origin: Vector3, yaw: number, ironParts: BufferGeometry[], brassParts: BufferGeometry[],
): void {
  const pierTopY = origin.y - 0.04; // >= 0.04 m clearance below rail_viaduct underside brackets
  // A pier never stands through a walkway: the span carries itself across instead.
  const walkY = walkwayAbove(origin.x, origin.z, PIER_WALK_PAD_M);
  if (walkY !== null && pierTopY > walkY - BRIDGE_DEPTH_M) return;
  const pierH = Math.max(4.0, pierTopY - ABYSS_FLOOR_Y);
  pushBox(ironParts, 0.92, pierH, 2.2, origin.x, ABYSS_FLOOR_Y + pierH * 0.5, origin.z, yaw);
  pushBox(brassParts, 1.36, 0.42, 2.68, origin.x, pierTopY - 0.24, origin.z, yaw);
}

/** Builds the 4 riveted iron & brass radial W10 docking aprons at `R = 12.8 m, Y = 0.25 m`. */
function buildHubDockingAprons(
  ironParts: BufferGeometry[],
  brassParts: BufferGeometry[],
  beaconMatrices: Matrix4[],
  lampSpots: Vector3[],
): void {
  for (const trunk of TRUNK_INDICES) {
    const angleRad = TRUNK_ANGLES_DEG[trunk] * DEG_TO_RAD;
    const cos = Math.cos(angleRad);
    const sin = Math.sin(angleRad);
    const yaw = Math.atan2(sin, -cos);
    const ax = cos * DOCK_APRON_RADIUS;
    const az = sin * DOCK_APRON_RADIUS;
    // Cradle cleanly beneath the converged viaduct underside (HUB_DOCK_Y - VIADUCT_RAIL_TOP_Y = -1.212 m)
    const cradleY = HUB_DOCK_Y - VIADUCT_RAIL_TOP_Y - 0.24;

    pushBox(ironParts, 2.9, 0.36, 5.4, ax, cradleY, az, yaw);
    pushBox(ironParts, 2.4, 0.72, 4.9, ax, cradleY - 0.56, az, yaw);
    pushBox(brassParts, 3.04, 0.14, 5.54, ax, cradleY + 0.24, az, yaw);

    for (const side of [-1, 1] as const) {
      const bx = ax - sin * side * 2.35;
      const bz = az + cos * side * 2.35;
      pushBox(ironParts, 0.44, 2.2, 0.44, bx, cradleY + 1.24, bz, yaw);
      pushBox(brassParts, 0.54, 0.16, 0.54, bx, cradleY + 2.42, bz, yaw);
      beaconMatrices.push(composeMat(bx, cradleY + 2.68, bz, 0, 1.05, 1.25, 1.05));
    }

    lampSpots.push(new Vector3(ax, HUB_DOCK_Y + 1.5, az));
    pushTrestlePier(new Vector3(ax, cradleY - 0.94, az), yaw, ironParts, brassParts);
  }
}

/** Procedural fallback used only when `rail_viaduct.glb` is unavailable (e.g. jsdom unit tests). */
function buildFallbackViaductMeshes(
  spanMatrices: readonly Matrix4[],
  group: Group,
  ownedGeometries: BufferGeometry[],
  ownedMaterials: Material[],
  ownedInstanced: InstancedMesh[],
): void {
  if (spanMatrices.length === 0) return;

  const deckParts: BufferGeometry[] = [];
  pushBox(deckParts, VIADUCT_NATIVE_LEN, 0.38, 3.0, 0, 1.1, 0);
  pushBox(deckParts, VIADUCT_NATIVE_LEN, 0.62, 0.28, 0, 1.32, -1.48);
  pushBox(deckParts, VIADUCT_NATIVE_LEN, 0.62, 0.28, 0, 1.32, 1.48);
  addInstanced(
    "rail:fallback-deck",
    mergeBucket(deckParts) ?? new BoxGeometry(VIADUCT_NATIVE_LEN, 0.4, 3.0),
    new MeshStandardMaterial({ color: new Color("#242930"), metalness: 0.82, roughness: 0.5 }),
    spanMatrices, group, ownedGeometries, ownedMaterials, ownedInstanced,
  );

  const railParts: BufferGeometry[] = [];
  pushBox(railParts, VIADUCT_NATIVE_LEN, 0.09, 0.1, 0, VIADUCT_RAIL_TOP_Y - 0.045, -0.75);
  pushBox(railParts, VIADUCT_NATIVE_LEN, 0.09, 0.1, 0, VIADUCT_RAIL_TOP_Y - 0.045, 0.75);
  addInstanced(
    "rail:fallback-rails",
    mergeBucket(railParts) ?? new BoxGeometry(VIADUCT_NATIVE_LEN, 0.1, 0.1),
    new MeshStandardMaterial({ color: new Color("#5a626d"), metalness: 0.9, roughness: 0.26 }),
    spanMatrices, group, ownedGeometries, ownedMaterials, ownedInstanced,
  );

  const insGeo = new CylinderGeometry(0.14, 0.18, 0.52, 8);
  insGeo.translate(0, 1.92, 1.66);
  addInstanced(
    "rail:fallback-insulators",
    insGeo,
    new MeshStandardMaterial({ color: new Color("#28b8ac"), metalness: 0.08, roughness: 0.18 }),
    spanMatrices, group, ownedGeometries, ownedMaterials, ownedInstanced,
  );
}

export function buildConvergingRailNetwork(kit: GlbKit, detail: 0 | 1 | 2): RailNetwork {
  const group = new Group();
  group.name = "converging-rail-network";

  const ownedGeometries: BufferGeometry[] = [];
  const ownedMaterials: Material[] = [];
  const ownedInstanced: InstancedMesh[] = [];
  const lampSpots: Vector3[] = [];

  const curves = {} as Record<SpecialistWorkshopId, CatmullRomCurve3>;
  const viaductMatrices: Matrix4[] = [];
  const ironParts: BufferGeometry[] = [];
  const brassParts: BufferGeometry[] = [];
  const beaconMatrices: Matrix4[] = [];
  const trunkBranchCount = new Map<TrunkIndex, number>();
  const targetStepM = detail === 0 ? 5.8 : detail === 1 ? 5.0 : 4.5;

  // 1. Sample every specialist viaduct cleanly end-to-end from t = 0.0 (workshop bay) to t = 1.0 (W10 dock)
  for (const id of SPECIALIST_WORKSHOP_IDS) {
    const curve = buildViaductCurve(id);
    curves[id] = curve;

    const trunk = WORKSHOP_SITES[id].trunkIndex;
    const branchSlot = trunkBranchCount.get(trunk) ?? 0;
    trunkBranchCount.set(trunk, branchSlot + 1);
    const branchOffsetY = branchSlot * TRUNK_BRANCH_STEP_Y;

    const segCount = Math.max(5, Math.round(curve.getLength() / targetStepM));
    const pts: Vector3[] = [];
    for (let i = 0; i <= segCount; i += 1) {
      const pt = curve.getPointAt(i / segCount);
      pt.y -= branchOffsetY;
      pts.push(pt);
    }
    // A joint exactly where the level crossing begins, so no span reaches onto the walkway.
    const inside = pts.findIndex((p) => Math.hypot(p.x, p.z) < LEVEL_CROSSING_OUTER_R);
    if (inside > 0) {
      let lo = (inside - 1) / segCount;
      let hi = inside / segCount;
      for (let k = 0; k < 24; k += 1) {
        const mid = (lo + hi) / 2;
        const p = curve.getPointAt(mid);
        if (Math.hypot(p.x, p.z) < LEVEL_CROSSING_OUTER_R) hi = mid;
        else lo = mid;
      }
      const joint = curve.getPointAt(hi);
      joint.y -= branchOffsetY;
      pts.splice(inside, 0, joint);
    }

    for (let i = 0; i < pts.length - 1; i += 1) {
      const p0 = pts[i];
      const p1 = pts[i + 1];
      const segLen = p0.distanceTo(p1);
      if (segLen < 0.05) continue;
      // On the level crossing the rails lie in a flush plate (built with the walkway), not on a viaduct.
      const mx = (p0.x + p1.x) / 2;
      const mz = (p0.z + p1.z) / 2;
      if (Math.hypot(mx, mz) < LEVEL_CROSSING_OUTER_R) continue;
      const dir = p1.clone().sub(p0).divideScalar(segLen);
      const mid = p0.clone().add(p1).multiplyScalar(0.5);

      const span = buildSpanMatrix(mid, dir, segLen, 1.0);
      viaductMatrices.push(span.matrix);

      const yaw = Math.atan2(-dir.z, dir.x);
      if (i > 0 && i < pts.length - 2 && i % 2 === 1) {
        pushTrestlePier(span.undersideOrigin, yaw, ironParts, brassParts);
      }
      if (i === 0 || i === Math.floor(pts.length * 0.5)) {
        lampSpots.push(mid.clone().add(new Vector3(0, 1.15, 0)));
      }
      if (i === 0) {
        for (const side of [-1, 1] as const) {
          const lp = p0.clone().addScaledVector(span.right, side * 1.48).addScaledVector(span.up, 0.56);
          beaconMatrices.push(composeMat(lp.x, lp.y, lp.z, 0, 0.85, 1.05, 0.85));
        }
      }
    }
  }

  // 2. Stamp `rail_viaduct.glb` once across all 9 continuous branches (9 draw calls)
  const stamped = kit.stampInstanced("rail_viaduct", viaductMatrices, group, "rail-viaduct-spans");
  if (stamped.length === 0) {
    buildFallbackViaductMeshes(viaductMatrices, group, ownedGeometries, ownedMaterials, ownedInstanced);
  }

  // 3. 4 radial W10 docking aprons + abyssal trestle piers & bronze capitals (2 merged static draw calls)
  buildHubDockingAprons(ironParts, brassParts, beaconMatrices, lampSpots);

  const addStaticMerged = (name: string, parts: BufferGeometry[], color: string, metalness: number, roughness: number): void => {
    const geo = mergeBucket(parts);
    if (!geo) return;
    const mat = new MeshStandardMaterial({ color: new Color(color), metalness, roughness });
    ownedGeometries.push(geo);
    ownedMaterials.push(mat);
    const mesh = new Mesh(geo, mat);
    mesh.name = name;
    mesh.matrixAutoUpdate = false;
    mesh.updateMatrix();
    group.add(mesh);
  };
  addStaticMerged("rail:structures-iron", ironParts, "#1f232b", 0.8, 0.56);
  addStaticMerged("rail:structures-brass", brassParts, "#8b6630", 0.85, 0.4);

  // 4. HDR warm tungsten viaduct & docking-apron beacon pin-lamps (1 InstancedMesh draw call)
  if (beaconMatrices.length > 0) {
    addInstanced(
      "rail:viaduct-beacon-lamps",
      new SphereGeometry(0.18, 8, 6),
      new MeshStandardMaterial({
        color: new Color("#ffd470"),
        emissive: new Color("#ff9d22"),
        emissiveIntensity: 1.85,
        roughness: 0.18,
        metalness: 0.06,
        toneMapped: false,
      }),
      beaconMatrices, group, ownedGeometries, ownedMaterials, ownedInstanced,
    );
  }

  return {
    group,
    curves,
    lampSpots,
    dispose(): void {
      for (const inst of ownedInstanced) inst.dispose();
      for (const geo of ownedGeometries) geo.dispose();
      for (const mat of ownedMaterials) mat.dispose();
      group.clear();
    },
  };
}
