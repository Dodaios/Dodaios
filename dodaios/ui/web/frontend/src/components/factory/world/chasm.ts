import {
  BoxGeometry, CircleGeometry, Color, CylinderGeometry, Group, InstancedMesh,
  Matrix4, Mesh, MeshStandardMaterial, SphereGeometry, Vector3,
  type BufferGeometry, type Material,
} from "three";

import {
  createAbyssDomeMaterial,
  createMidChasmMistMaterial,
  createMoltenPoolMaterial,
  createShaftWallShaderMaterial,
} from "../shaders/abyssShaders";
import type { GlbKit } from "./glbKit";
import {
  addInstanced, composeMat, mergeBucket, normalizeGeometry, pushBox, pushCylinder,
} from "./meshBuildUtils";
import { SHAFT_WALL_RADIUS } from "./topology";

/**
 * Subterranean Industrial Megastructure Chasm (F054).
 *
 * Builds the crimson-amber furnace shaft surrounding all 10 workshops: GLSL
 * abyssal dome, molten convection pit floor, towering circular shaft wall with
 * 24 riveted pilasters, 4 deep buttress ring galleries, 3 crisscrossing curved
 * viaduct rings lined with HDR tungsten pin-lamps, turquoise ceramic
 * insulators, giant 2.2x flanged steam pipe mains, and overhead vaulted gantry
 * ring trusses. Strictly <= 22 draw calls total.
 */

export interface ChasmWorld {
  group: Group;
  update(time: number, still: boolean): void;
  lampSpots: Vector3[];
  dispose(): void;
}

const SHAFT_RADIUS = SHAFT_WALL_RADIUS - 1.0; // 85.0 m inner shaft wall
const SHAFT_BOTTOM_Y = -55.0;
const SHAFT_TOP_Y = 48.0;
const SHAFT_HEIGHT = SHAFT_TOP_Y - SHAFT_BOTTOM_Y;
const SHAFT_MID_Y = (SHAFT_BOTTOM_Y + SHAFT_TOP_Y) * 0.5;
const MOLTEN_FLOOR_Y = -52.0;
const PILASTER_COUNT = 24;
const GALLERY_LEVELS: readonly number[] = [-28, -16, -5, 24];

interface ViaductRingSpec {
  readonly y: number;
  readonly radius: number;
  readonly offsetX: number;
  readonly offsetZ: number;
  readonly deckWidth: number;
  readonly segments: number;
  readonly lampStride: number;
}

const VIADUCT_RINGS: readonly ViaductRingSpec[] = [
  { y: -22, radius: 52, offsetX: 4.5, offsetZ: -3.5, deckWidth: 3.4, segments: 36, lampStride: 3 },
  { y: -13, radius: 64, offsetX: -4.0, offsetZ: 4.0, deckWidth: 3.6, segments: 40, lampStride: 3 },
  { y: 26, radius: 66, offsetX: 0.0, offsetZ: 0.0, deckWidth: 3.5, segments: 40, lampStride: 4 },
];

/** Monumental riveted iron shaft pilaster (H-column + bolted collar bands every 14 m). */
function createPilasterGeometry(): BufferGeometry {
  const parts: BufferGeometry[] = [];
  pushBox(parts, 1.35, SHAFT_HEIGHT, 0.72, 0, 0, 0);
  pushBox(parts, 0.36, SHAFT_HEIGHT - 0.1, 1.85, -0.78, 0, 0);
  pushBox(parts, 0.36, SHAFT_HEIGHT - 0.1, 1.85, 0.78, 0, 0);
  for (let y = -42; y <= 38; y += 14) {
    pushBox(parts, 2.28, 0.65, 2.24, 0, y, 0);
    pushBox(parts, 2.48, 0.24, 2.44, 0, y + 0.48, 0);
  }
  return mergeBucket(parts) ?? new BoxGeometry(1.8, SHAFT_HEIGHT, 1.8);
}

/** Builds 4 buttress ring galleries, 3 crisscrossing viaduct rings, steam risers & pin-lamps. */
function buildRingArchitecture(
  ironParts: BufferGeometry[],
  bronzeParts: BufferGeometry[],
  steelParts: BufferGeometry[],
  uplightParts: BufferGeometry[],
  lampMatrices: Matrix4[],
  lampSpots: Vector3[],
  detail: 0 | 1 | 2,
): void {
  const gallerySegs = detail === 0 ? 24 : 36;
  const galleryR = SHAFT_RADIUS - 3.6;

  for (const y of GALLERY_LEVELS) {
    for (let i = 0; i < gallerySegs; i += 1) {
      const am = ((i + 0.5) / gallerySegs) * Math.PI * 2;
      const chord = 2 * galleryR * Math.sin(Math.PI / gallerySegs) - 0.08;
      const cos = Math.cos(am);
      const sin = Math.sin(am);
      const yaw = -am;

      pushBox(ironParts, 4.4, 0.55, chord, cos * galleryR, y, sin * galleryR, yaw);
      pushBox(ironParts, 1.1, 1.45, chord - 0.06, cos * (galleryR - 2.15), y - 1.03, sin * (galleryR - 2.15), yaw);
      pushBox(bronzeParts, 0.45, 0.32, chord - 0.08, cos * (galleryR - 2.15), y + 0.48, sin * (galleryR - 2.15), yaw);

      if (y < 0) {
        pushBox(uplightParts, 0.38, 0.09, chord - 0.14, cos * (galleryR - 2.15), y - 1.82, sin * (galleryR - 2.15), yaw);
      }

      if (i % 3 === 0) {
        const lx = cos * (galleryR - 2.05);
        const lz = sin * (galleryR - 2.05);
        pushBox(bronzeParts, 0.24, 0.52, 0.24, lx, y + 0.92, lz, yaw);
        lampMatrices.push(composeMat(lx, y + 1.32, lz, 0, 1.15, 1.45, 1.15));
        if (y < 0) {
          pushBox(uplightParts, 0.09, 1.24, 0.22, cos * (galleryR - 2.76), y - 1.03, sin * (galleryR - 2.76), yaw);
        }
        if ((y === -16 || y === -5) && i % 9 === 0) lampSpots.push(new Vector3(lx, y + 1.6, lz));
      }
    }
  }

  for (const ring of VIADUCT_RINGS) {
    const segs = detail === 0 ? Math.round(ring.segments * 0.65) : ring.segments;
    const halfW = ring.deckWidth * 0.5;
    for (let i = 0; i < segs; i += 1) {
      const am = ((i + 0.5) / segs) * Math.PI * 2;
      const chord = 2 * ring.radius * Math.sin(Math.PI / segs) - 0.14;
      const cos = Math.cos(am);
      const sin = Math.sin(am);
      const cx = ring.offsetX + cos * ring.radius;
      const cz = ring.offsetZ + sin * ring.radius;
      const yaw = -am;

      pushBox(ironParts, ring.deckWidth, 0.36, chord, cx, ring.y, cz, yaw);
      for (const side of [-1, 1] as const) {
        const rx = cx + cos * side * (halfW + 0.2);
        const rz = cz + sin * side * (halfW + 0.2);
        pushBox(ironParts, 0.34, 0.88, chord - 0.04, rx, ring.y + 0.28, rz, yaw);
        pushBox(bronzeParts, 0.42, 0.14, chord - 0.06, rx, ring.y + 0.81, rz, yaw);
        pushBox(steelParts, 0.12, 0.12, chord - 0.06, cx + cos * side * 0.78, ring.y + 0.27, cz + sin * side * 0.78, yaw);
      }

      if (ring.y < 0) {
        pushBox(uplightParts, ring.deckWidth * 0.68, 0.08, chord - 0.14, cx, ring.y - 0.25, cz, yaw);
        for (const side of [-1, 1] as const) {
          const ux = cx + cos * side * (halfW + 0.42);
          const uz = cz + sin * side * (halfW + 0.42);
          pushBox(uplightParts, 0.08, 0.14, chord - 0.14, ux, ring.y - 0.04, uz, yaw);
        }
        if (i % 4 === 0) {
          const legH = ring.y - MOLTEN_FLOOR_Y - 0.64;
          pushBox(ironParts, 0.9, legH, 0.9, cx, MOLTEN_FLOOR_Y + legH * 0.5, cz, yaw);
          pushBox(bronzeParts, 1.35, 0.38, 1.35, cx, ring.y - 0.41, cz, yaw);
          pushBox(uplightParts, 1.42, 0.1, 1.42, cx, ring.y - 0.67, cz, yaw);
        }
      }

      if (i % ring.lampStride === 0) {
        const innerR = ring.radius - halfW - 0.2;
        const lx = ring.offsetX + cos * innerR;
        const lz = ring.offsetZ + sin * innerR;
        pushBox(bronzeParts, 0.18, 0.42, 0.18, lx, ring.y + 1.12, lz, yaw);
        lampMatrices.push(composeMat(lx, ring.y + 1.48, lz, 0, 1.0, 1.35, 1.0));
        if (i % (ring.lampStride * 3) === 0) lampSpots.push(new Vector3(lx, ring.y + 1.75, lz));
      }
    }
  }

  // Continuous giant flanged vertical steam pipe riser barrels along shaft wall
  const riserCount = detail === 0 ? 8 : 12;
  const riserR = SHAFT_RADIUS - 2.6;
  for (let i = 0; i < riserCount; i += 1) {
    const a = ((i + 0.5) / riserCount) * Math.PI * 2;
    const px = Math.cos(a) * riserR;
    const pz = Math.sin(a) * riserR;
    pushCylinder(ironParts, 0.62, SHAFT_HEIGHT - 2, 10, px, SHAFT_MID_Y, pz);
    for (let fy = -44; fy <= 36; fy += 16) pushCylinder(bronzeParts, 0.92, 0.42, 10, px, fy, pz);
  }
}

/** World matrices for turquoise insulators, 2.2x steam pipe mains, and overhead gantry trusses. */
function buildKitMatrices(detail: 0 | 1 | 2): {
  insulators: Matrix4[];
  steamPipes: Matrix4[];
  gantryBeams: Matrix4[];
} {
  const insulators: Matrix4[] = [];
  const steamPipes: Matrix4[] = [];
  const gantryBeams: Matrix4[] = [];
  const ringCount = detail === 0 ? 6 : detail === 1 ? 8 : 12;
  const gantryR = 44.0;

  for (let i = 0; i < ringCount; i += 1) {
    const a = (i / ringCount) * Math.PI * 2;
    const r = SHAFT_RADIUS - 3.6;
    insulators.push(composeMat(Math.cos(a) * r, i % 2 === 0 ? 11.2 : -4.4, Math.sin(a) * r, -a + Math.PI, 1.85));
    insulators.push(composeMat(Math.cos(a) * gantryR, 30.2, Math.sin(a) * gantryR, -a + Math.PI * 0.5, 1.75));
  }

  const pipeHeights = [-27.6, -15.6, -4.6, 12.0];
  for (let i = 0; i < ringCount; i += 1) {
    const a = ((i + 0.5) / ringCount) * Math.PI * 2;
    const r = SHAFT_RADIUS - 4.3;
    const yaw = Math.atan2(Math.sin(a), -Math.cos(a));
    steamPipes.push(composeMat(Math.cos(a) * r, pipeHeights[i % pipeHeights.length], Math.sin(a) * r, yaw, 2.2));
  }

  const gantryCount = detail === 0 ? 8 : 12;
  const chordLen = 2 * gantryR * Math.sin(Math.PI / gantryCount) - 0.5;
  const chordR = gantryR * Math.cos(Math.PI / gantryCount);
  const scaleX = chordLen / 8.05; // gantry_beam.glb native X span is 8.05 m
  for (let i = 0; i < gantryCount; i += 1) {
    const am = ((i + 0.5) / gantryCount) * Math.PI * 2;
    gantryBeams.push(composeMat(Math.cos(am) * chordR, 26.5, Math.sin(am) * chordR, -am + Math.PI * 0.5, scaleX, 2.0, 2.0));
  }

  return { insulators, steamPipes, gantryBeams };
}

interface MaterialBucket {
  readonly material: Material;
  readonly renderOrder: number;
  readonly geometries: BufferGeometry[];
}

/**
 * Consolidates stamped GLB InstancedMeshes and static ring architecture by
 * shared PBR material name into one static Mesh per unique material, keeping
 * total chasm draw calls strictly <= 22 while preserving GlbKit PBR finishes.
 */
function consolidateStampedMeshes(
  stampedMeshes: readonly InstancedMesh[],
  extraIron: BufferGeometry[],
  extraBronze: BufferGeometry[],
  extraSteel: BufferGeometry[],
  target: Group,
  ownedGeometries: BufferGeometry[],
  ownedMaterials: Material[],
): void {
  const buckets = new Map<string, MaterialBucket>();
  const instMat = new Matrix4();

  for (const instanced of stampedMeshes) {
    const mat = Array.isArray(instanced.material) ? instanced.material[0] : instanced.material;
    const key = mat.name || `mat_${buckets.size}`;
    let bucket = buckets.get(key);
    if (!bucket) {
      bucket = { material: mat, renderOrder: instanced.renderOrder, geometries: [] };
      buckets.set(key, bucket);
    }
    const baseGeo = normalizeGeometry(instanced.geometry);
    for (let i = 0; i < instanced.count; i += 1) {
      instanced.getMatrixAt(i, instMat);
      const copy = baseGeo.clone();
      copy.applyMatrix4(instMat);
      bucket.geometries.push(copy);
    }
    baseGeo.dispose();
  }

  const attachOrFallback = (key: string, parts: BufferGeometry[], fallbackName: string, makeMat: () => Material): void => {
    if (parts.length === 0) return;
    const existing = buckets.get(key);
    if (existing) {
      existing.geometries.push(...parts);
      return;
    }
    const mat = makeMat();
    ownedMaterials.push(mat);
    buckets.set(fallbackName, { material: mat, renderOrder: 0, geometries: [...parts] });
  };

  attachOrFallback("M_OiledIron", extraIron, "chasm_iron", () => new MeshStandardMaterial({ color: new Color("#252a31"), metalness: 0.8, roughness: 0.54 }));
  attachOrFallback("M_AgedBronze", extraBronze, "chasm_bronze", () => new MeshStandardMaterial({ color: new Color("#846030"), metalness: 0.85, roughness: 0.44 }));
  attachOrFallback("M_MachinedSteel", extraSteel, "chasm_steel", () => new MeshStandardMaterial({ color: new Color("#555d68"), metalness: 0.88, roughness: 0.3 }));

  for (const [key, bucket] of buckets) {
    const merged = mergeBucket(bucket.geometries);
    if (!merged) continue;
    ownedGeometries.push(merged);
    const mesh = new Mesh(merged, bucket.material);
    mesh.name = `chasm:${key}`;
    mesh.renderOrder = bucket.renderOrder;
    mesh.matrixAutoUpdate = false;
    mesh.updateMatrix();
    target.add(mesh);
  }
}

export function buildMegastructureChasm(kit: GlbKit, detail: 0 | 1 | 2): ChasmWorld {
  const group = new Group();
  group.name = "megastructure-chasm";

  const ownedGeometries: BufferGeometry[] = [];
  const ownedMaterials: Material[] = [];
  const ownedInstanced: InstancedMesh[] = [];
  const lampSpots: Vector3[] = [];

  const addStatic = (name: string, geo: BufferGeometry, mat: Material, y = 0, rx = 0, renderOrder = 0, cull = true): void => {
    ownedGeometries.push(geo);
    ownedMaterials.push(mat);
    const mesh = new Mesh(geo, mat);
    mesh.name = name;
    mesh.position.y = y;
    mesh.rotation.x = rx;
    mesh.renderOrder = renderOrder;
    mesh.frustumCulled = cull;
    mesh.matrixAutoUpdate = false;
    mesh.updateMatrix();
    group.add(mesh);
  };

  // 1. Abyssal dome (1), cavernous fiery furnace pit floor at Y = -52 m (1),
  //    vaulted crimson-amber circular shaft wall (1), and mid-chasm crimson mist curtain (1)
  const domeMat = createAbyssDomeMaterial({ heatIntensity: 0.92 });
  const moltenMat = createMoltenPoolMaterial({ abyssFloor: true, intensity: 0.92, scale: 4.5 });
  const shaftWallMat = createShaftWallShaderMaterial({
    bayCount: PILASTER_COUNT,
    shaftBottomY: SHAFT_BOTTOM_Y,
    shaftTopY: SHAFT_TOP_Y,
  });
  const mistCurtainMat = createMidChasmMistMaterial({ opacity: 0.28 });
  const segs = detail === 0 ? 32 : 48;
  addStatic("chasm:abyss-dome", new SphereGeometry(175, 32, 20), domeMat, 0, 0, -10, false);
  addStatic("chasm:molten-floor", new CircleGeometry(SHAFT_RADIUS + 1.5, segs), moltenMat, MOLTEN_FLOOR_Y, -Math.PI * 0.5);
  addStatic(
    "chasm:shaft-wall",
    new CylinderGeometry(SHAFT_RADIUS, SHAFT_RADIUS, SHAFT_HEIGHT, segs, 1, true),
    shaftWallMat,
    SHAFT_MID_Y,
  );
  addStatic(
    "chasm:mist-curtain",
    new CylinderGeometry(68, 68, 42, 32, 1, true),
    mistCurtainMat,
    -6,
    0,
    -5,
    false,
  );

  // 2. 24 monumental vertical riveted iron pilaster columns (1 InstancedMesh draw call)
  const pilasterMatrices: Matrix4[] = [];
  const pilasterR = SHAFT_RADIUS - 1.35;
  for (let i = 0; i < PILASTER_COUNT; i += 1) {
    const a = (i / PILASTER_COUNT) * Math.PI * 2;
    pilasterMatrices.push(composeMat(Math.cos(a) * pilasterR, SHAFT_MID_Y, Math.sin(a) * pilasterR, Math.atan2(Math.sin(a), -Math.cos(a))));
  }
  addInstanced(
    "chasm:pilasters",
    createPilasterGeometry(),
    new MeshStandardMaterial({ color: new Color("#262b33"), metalness: 0.82, roughness: 0.48 }),
    pilasterMatrices, group, ownedGeometries, ownedMaterials, ownedInstanced,
  );

  // 3. Buttress galleries, 3 lower/upper viaduct rings, steam risers, uplight rims & lamp transforms
  const ironParts: BufferGeometry[] = [];
  const bronzeParts: BufferGeometry[] = [];
  const steelParts: BufferGeometry[] = [];
  const uplightParts: BufferGeometry[] = [];
  const lampMatrices: Matrix4[] = [];
  buildRingArchitecture(ironParts, bronzeParts, steelParts, uplightParts, lampMatrices, lampSpots, detail);

  // 4. Stamp Blender GLB kits (insulators, 2.2x steam pipes, vaulted gantry beams) & consolidate
  const { insulators, steamPipes, gantryBeams } = buildKitMatrices(detail);
  const staging = new Group();
  const stamped: InstancedMesh[] = [
    ...kit.stampInstanced("insulator_turquoise", insulators, staging, "chasm-insulators"),
    ...kit.stampInstanced("steam_pipe_kit", steamPipes, staging, "chasm-steam-pipes"),
    ...kit.stampInstanced("gantry_beam", gantryBeams, staging, "chasm-gantry-beams"),
  ];
  consolidateStampedMeshes(stamped, ironParts, bronzeParts, steelParts, group, ownedGeometries, ownedMaterials);
  staging.clear();

  if (stamped.length === 0 && insulators.length > 0) {
    addInstanced(
      "chasm:insulators-fallback",
      new CylinderGeometry(0.18, 0.22, 0.65, 10),
      new MeshStandardMaterial({ color: new Color("#26b3a8"), metalness: 0.08, roughness: 0.18 }),
      insulators, group, ownedGeometries, ownedMaterials, ownedInstanced,
    );
  }

  // 5. Warm crimson-amber uplight rim accents on lower viaduct rings & buttresses (1 merged static draw call)
  const uplightGeo = mergeBucket(uplightParts);
  if (uplightGeo) {
    addStatic(
      "chasm:uplight-rims",
      uplightGeo,
      new MeshStandardMaterial({
        color: new Color("#ff7e2e"),
        emissive: new Color("#e84a0c"),
        emissiveIntensity: 1.45,
        roughness: 0.35,
        metalness: 0.15,
        toneMapped: false,
      }),
    );
  }

  // 6. Warm amber tungsten deck pin-lamps (1 InstancedMesh draw call, HDR emissive 1.8)
  if (lampMatrices.length > 0) {
    addInstanced(
      "chasm:pin-lamps",
      new SphereGeometry(0.22, 8, 6),
      new MeshStandardMaterial({
        color: new Color("#ffcf68"), emissive: new Color("#ff9c24"), emissiveIntensity: 1.8,
        roughness: 0.2, metalness: 0.08, toneMapped: false,
      }),
      lampMatrices, group, ownedGeometries, ownedMaterials, ownedInstanced,
    );
  }

  return {
    group,
    lampSpots,
    update(time: number, still: boolean): void {
      const t = still ? 0 : time;
      domeMat.uniforms.uTime.value = t;
      moltenMat.uniforms.uTime.value = t;
      shaftWallMat.uniforms.uTime.value = t;
      mistCurtainMat.uniforms.uTime.value = t;
    },
    dispose(): void {
      for (const inst of ownedInstanced) inst.dispose();
      for (const geo of ownedGeometries) geo.dispose();
      for (const mat of ownedMaterials) mat.dispose();
      group.clear();
    },
  };
}
