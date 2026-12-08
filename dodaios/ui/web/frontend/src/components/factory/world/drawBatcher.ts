import {
  Bone, BufferAttribute, BufferGeometry, CanvasTexture, Color, DataTexture, Float32BufferAttribute,
  FloatType, FrontSide, Group, InstancedMesh, Matrix4, Mesh, MeshBasicMaterial,
  MeshStandardMaterial, NearestFilter, NoColorSpace, RepeatWrapping, RGBAFormat, ShaderMaterial,
  Skeleton, SkinnedMesh, SRGBColorSpace, Uint16BufferAttribute, UnsignedByteType,
  type Material, type Object3D, type Scene,
} from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";

import { applyIndustrialSurfaceShader } from "../shaders/industrialPbrPatch";

/**
 * Runtime Static & Skinned Rigid-Body Draw-Call Batcher.
 *
 * Probes transforms and material signatures at `t = 0.0` and `t = 4.7`:
 * 1. Packs static & rigid opaque untextured PBR materials into a 128-slot PBR atlas
 *    with `vertexColors: true` (preserving Blender-baked `COLOR_0` Vertex AO and
 *    per-vertex terrain tinting without extra draw calls), and static opaque HDR
 *    emissive/lamp materials into a 64-slot linear HDR atlas.
 * 2. Merges static `Mesh` & static `InstancedMesh` geometry verbatim (zero runtime
 *    decimation or vertex quantization) into low-draw-call batches.
 * 3. Consolidates animated rigid-body meshes across all 10 workshops into WebGL2
 *    `SkinnedMesh` batches driven by lightweight bone syncing (`syncDynamic()`).
 */
export interface StaticBatchResult {
  readonly group: Group;
  readonly mergedDrawCalls: number;
  readonly sourceMeshesHidden: number;
  syncDynamic(): void;
  dispose(): void;
}

const EPS = 1e-4;
/**
 * Static batches are cut into squares of this size (by where each piece stands), so the
 * renderer skips the squares outside the view instead of drawing the whole works each frame.
 */
const SECTOR_M = 36;
/** A piece larger than this (a shaft wall, the dome) stays in one batch for the whole world. */
const SECTOR_MAX_SPAN_M = 48;
const ATLAS_SLOTS = 128;
const EMISSIVE_SLOTS = 64;
const _mA = new Matrix4();
const _mB = new Matrix4();
const _inv = new Matrix4();
const _col = new Color();

class StaticPbrAtlas {
  private readonly colorData = new Uint8Array(ATLAS_SLOTS * 4);
  private readonly mrData = new Uint8Array(ATLAS_SLOTS * 4);
  private readonly slots = new Map<string, number>();
  private nextSlot = 0;
  readonly colorMap: DataTexture;
  readonly mrMap: DataTexture;
  readonly material: MeshStandardMaterial;

  constructor() {
    this.colorMap = new DataTexture(this.colorData, ATLAS_SLOTS, 1, RGBAFormat, UnsignedByteType);
    this.colorMap.colorSpace = SRGBColorSpace;
    this.colorMap.minFilter = this.colorMap.magFilter = NearestFilter;
    this.colorMap.generateMipmaps = false;
    this.mrMap = new DataTexture(this.mrData, ATLAS_SLOTS, 1, RGBAFormat, UnsignedByteType);
    this.mrMap.colorSpace = NoColorSpace;
    this.mrMap.minFilter = this.mrMap.magFilter = NearestFilter;
    this.mrMap.generateMipmaps = false;
    this.material = applyIndustrialSurfaceShader(
      new MeshStandardMaterial({
        name: "M_StaticBatchAtlas", color: 0xffffff, map: this.colorMap,
        roughness: 1, metalness: 1, roughnessMap: this.mrMap, metalnessMap: this.mrMap,
        vertexColors: true, envMapIntensity: 0.95,
      }),
    );
  }

  register(mat: MeshStandardMaterial): number {
    _col.copy(mat.color).convertLinearToSRGB();
    const r = Math.min(255, Math.max(0, Math.round(_col.r * 255)));
    const g = Math.min(255, Math.max(0, Math.round(_col.g * 255)));
    const b = Math.min(255, Math.max(0, Math.round(_col.b * 255)));
    const ro = Math.min(255, Math.max(0, Math.round(mat.roughness * 255)));
    const me = Math.min(255, Math.max(0, Math.round(mat.metalness * 255)));
    const key = `${r}:${g}:${b}:${ro}:${me}`;
    let slot = this.slots.get(key);
    if (slot === undefined) {
      slot = Math.min(this.nextSlot, ATLAS_SLOTS - 1);
      if (this.nextSlot < ATLAS_SLOTS) this.nextSlot += 1;
      const o = slot * 4;
      this.colorData.set([r, g, b, 255], o);
      this.mrData.set([255, ro, me, 255], o);
      this.colorMap.needsUpdate = this.mrMap.needsUpdate = true;
      this.slots.set(key, slot);
    }
    return (slot + 0.5) / ATLAS_SLOTS;
  }

  dispose(): void { this.material.dispose(); this.colorMap.dispose(); this.mrMap.dispose(); this.slots.clear(); }
}

class StaticEmissiveAtlas {
  private readonly data = new Float32Array(EMISSIVE_SLOTS * 4);
  private readonly slots = new Map<string, number>();
  private nextSlot = 0;
  readonly map: DataTexture;
  readonly material: MeshBasicMaterial;

  constructor() {
    this.map = new DataTexture(this.data, EMISSIVE_SLOTS, 1, RGBAFormat, FloatType);
    this.map.colorSpace = NoColorSpace;
    this.map.minFilter = this.map.magFilter = NearestFilter;
    this.map.generateMipmaps = false;
    this.material = new MeshBasicMaterial({ name: "M_StaticEmissiveAtlas", color: 0xffffff, map: this.map, toneMapped: false });
  }

  register(mat: MeshStandardMaterial | MeshBasicMaterial): number {
    let r: number, g: number, b: number;
    if (mat instanceof MeshStandardMaterial) {
      const k = mat.emissiveIntensity;
      r = mat.emissive.r * k + mat.color.r * 0.14;
      g = mat.emissive.g * k + mat.color.g * 0.14;
      b = mat.emissive.b * k + mat.color.b * 0.14;
    } else {
      r = mat.color.r; g = mat.color.g; b = mat.color.b;
    }
    const key = `${Math.round(r * 100)}:${Math.round(g * 100)}:${Math.round(b * 100)}`;
    let slot = this.slots.get(key);
    if (slot === undefined) {
      slot = Math.min(this.nextSlot, EMISSIVE_SLOTS - 1);
      if (this.nextSlot < EMISSIVE_SLOTS) this.nextSlot += 1;
      const o = slot * 4;
      this.data[o] = r; this.data[o + 1] = g; this.data[o + 2] = b; this.data[o + 3] = 1;
      this.map.needsUpdate = true;
      this.slots.set(key, slot);
    }
    return (slot + 0.5) / EMISSIVE_SLOTS;
  }

  dispose(): void { this.material.dispose(); this.map.dispose(); this.slots.clear(); }
}

function isVis(obj: Object3D): boolean {
  for (let c: Object3D | null = obj; c; c = c.parent) if (!c.visible) return false;
  return true;
}

function isExcl(obj: Object3D, ex: ReadonlySet<Object3D>): boolean {
  for (let c: Object3D | null = obj; c; c = c.parent) if (ex.has(c)) return true;
  return false;
}

function arrMatch(a: ArrayLike<number>, b: ArrayLike<number>): boolean {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) if (Math.abs(a[i] - b[i]) > EPS) return false;
  return true;
}

function matSig(mat: Material): string {
  const base = `${mat.type}|${mat.side}|${mat.transparent ? 1 : 0}|${mat.depthWrite ? 1 : 0}|${mat.toneMapped ? 1 : 0}|${mat.vertexColors ? 1 : 0}|${Math.round(mat.opacity * 100)}`;
  if (mat instanceof MeshStandardMaterial) {
    return `${base}|${mat.color.getHexString()}|${mat.emissive.getHexString()}|${Math.round(mat.emissiveIntensity * 100)}|${Math.round(mat.roughness * 100)}|${Math.round(mat.metalness * 100)}|${mat.map?.uuid ?? ""}|${mat.bumpMap?.uuid ?? ""}|${mat.roughnessMap?.uuid ?? ""}`;
  }
  if (mat instanceof MeshBasicMaterial) return `${base}|${mat.color.getHexString()}|${mat.map?.uuid ?? ""}`;
  return `${base}|${mat.uuid}`;
}

function isAtlasEligible(mat: Material): mat is MeshStandardMaterial {
  if (!(mat instanceof MeshStandardMaterial) || mat.transparent || mat.opacity < 1 || mat.side !== FrontSide) return false;
  if (mat.map || mat.normalMap || mat.bumpMap || mat.roughnessMap || mat.metalnessMap || mat.emissiveMap || mat.alphaMap) return false;
  return mat.emissiveIntensity <= 0.001 || (mat.emissive.r + mat.emissive.g + mat.emissive.b) <= 0.001;
}

function isEmissiveAtlasEligible(mat: Material): mat is MeshStandardMaterial | MeshBasicMaterial {
  if (mat.transparent || mat.opacity < 1 || mat.side !== FrontSide || mat.vertexColors) return false;
  if (mat instanceof MeshBasicMaterial) return !mat.map && !mat.alphaMap;
  if (mat instanceof MeshStandardMaterial) {
    if (mat.map || mat.normalMap || mat.bumpMap || mat.roughnessMap || mat.metalnessMap || mat.emissiveMap || mat.alphaMap) return false;
    return mat.emissiveIntensity > 0.25 && (mat.emissive.r + mat.emissive.g + mat.emissive.b) > 0.05;
  }
  return false;
}

function isCandidate(obj: Object3D, ex: ReadonlySet<Object3D>): obj is Mesh {
  if (!(obj instanceof Mesh) || isExcl(obj, ex)) return false;
  if ((obj as Mesh & { isSkinnedMesh?: boolean }).isSkinnedMesh) return false;
  if (obj.morphTargetInfluences && obj.morphTargetInfluences.length > 0) return false;
  if (obj instanceof InstancedMesh && (obj.instanceColor || obj.count <= 0)) return false;
  if (Array.isArray(obj.material) || !obj.material) return false;
  const mat = obj.material;
  if (mat instanceof ShaderMaterial) return false;
  const map = (mat as Material & { map?: unknown }).map;
  if (map instanceof CanvasTexture && map.wrapS !== RepeatWrapping) return false;
  if (mat.transparent) {
    if (mat.depthWrite || obj.renderOrder < 4 || !(mat instanceof MeshStandardMaterial) || mat.map || mat.normalMap || mat.bumpMap) return false;
  } else if (mat.opacity < 1 || obj.renderOrder !== 0) return false;
  return (obj.geometry.getAttribute("position")?.count ?? 0) > 0;
}

function copyAttr(attr: BufferAttribute, itemSize: number, flip: boolean): Float32BufferAttribute {
  const n = attr.count;
  const out = new Float32Array(n * itemSize);
  for (let i = 0; i < n; i += 1) {
    const b = i * itemSize;
    out[b] = attr.getX(i);
    if (itemSize > 1) out[b + 1] = attr.getY(i);
    if (itemSize > 2) out[b + 2] = attr.getZ(i);
  }
  if (flip) {
    for (let t = 0; t + 2 < n; t += 3) {
      const a = (t + 1) * itemSize;
      const b = (t + 2) * itemSize;
      for (let k = 0; k < itemSize; k += 1) { const tmp = out[a + k]; out[a + k] = out[b + k]; out[b + k] = tmp; }
    }
  }
  return new Float32BufferAttribute(out, itemSize);
}

function bakeGeo(
  src: BufferGeometry,
  matrix: Matrix4,
  atlasU: number | null,
  boneIdx: number | null,
  preserveVertexColors: boolean,
): BufferGeometry | null {
  const det = matrix.determinant();
  if (Math.abs(det) < 1e-9) return null;
  const plain = src.index ? src.toNonIndexed() : src.clone();
  plain.applyMatrix4(matrix);
  if (!plain.getAttribute("normal")) plain.computeVertexNormals();
  const pos = plain.getAttribute("position") as BufferAttribute | undefined;
  const norm = plain.getAttribute("normal") as BufferAttribute | undefined;
  if (!pos || !norm || pos.count === 0) { plain.dispose(); return null; }
  const flip = det < 0;
  const uv = plain.getAttribute("uv") as BufferAttribute | undefined;
  const col = preserveVertexColors ? (plain.getAttribute("color") as BufferAttribute | undefined) : undefined;
  const geo = new BufferGeometry();
  geo.setAttribute("position", copyAttr(pos, 3, flip));
  geo.setAttribute("normal", copyAttr(norm, 3, flip));
  if (atlasU !== null) {
    const uvs = new Float32Array(pos.count * 2);
    for (let i = 0; i < pos.count; i += 1) { uvs[i * 2] = atlasU; uvs[i * 2 + 1] = 0.5; }
    geo.setAttribute("uv", new Float32BufferAttribute(uvs, 2));
  } else {
    geo.setAttribute("uv", uv ? copyAttr(uv, 2, flip) : new Float32BufferAttribute(new Float32Array(pos.count * 2), 2));
  }
  if (col && col.count === pos.count) {
    geo.setAttribute("color", copyAttr(col, 3, flip));
  } else {
    const ones = new Float32Array(pos.count * 3);
    ones.fill(1);
    geo.setAttribute("color", new Float32BufferAttribute(ones, 3));
  }
  if (boneIdx !== null) {
    const si = new Uint16Array(pos.count * 4);
    const sw = new Float32Array(pos.count * 4);
    for (let i = 0; i < pos.count; i += 1) { si[i * 4] = boneIdx; sw[i * 4] = 1; }
    geo.setAttribute("skinIndex", new Uint16BufferAttribute(si, 4));
    geo.setAttribute("skinWeight", new Float32BufferAttribute(sw, 4));
  }
  plain.dispose();
  return geo;
}

interface Snap { m0: Float32Array; im0: Float32Array | null; sig0: string; ancM0: Map<Object3D, Float32Array> }
interface StaticBucket { mat: Material; renderOrder: number; label: string; baseKey: string; geos: BufferGeometry[]; srcs: Set<Mesh> }
interface SkinnedBucket { mat: Material; renderOrder: number; label: string; boneMap: Map<Object3D, number>; roots: Object3D[]; geos: BufferGeometry[]; srcs: Set<Mesh> }

export function batchStaticSceneMeshes(
  scene: Scene,
  stepAt: (time: number) => void,
  excludeRoots: readonly Object3D[],
): StaticBatchResult {
  const excluded = new Set<Object3D>(excludeRoots);
  const snaps = new Map<Mesh, Snap>();
  const atlas = new StaticPbrAtlas();
  const emissiveAtlas = new StaticEmissiveAtlas();

  stepAt(0.0);
  scene.updateMatrixWorld(true);
  scene.traverse((obj) => {
    if (!isCandidate(obj, excluded) || !isVis(obj)) return;
    const ancM0 = new Map<Object3D, Float32Array>();
    for (let p = obj.parent; p && p !== scene; p = p.parent) ancM0.set(p, new Float32Array(p.matrixWorld.elements));
    snaps.set(obj, {
      m0: new Float32Array(obj.matrixWorld.elements),
      im0: obj instanceof InstancedMesh ? new Float32Array(obj.instanceMatrix.array) : null,
      sig0: matSig(obj.material as Material),
      ancM0,
    });
  });

  stepAt(4.7);
  scene.updateMatrixWorld(true);

  const staticBuckets = new Map<string, StaticBucket>();
  const skinnedBuckets = new Map<string, SkinnedBucket>();
  const classify = (mesh: Mesh, mat: Material, stable: boolean): { key: string; mat: Material; atlasU: number | null; label: string } => {
    if (stable && isAtlasEligible(mat)) return { key: "atlas", mat: atlas.material, atlasU: atlas.register(mat), label: "atlas" };
    if (stable && isEmissiveAtlasEligible(mat)) return { key: "emissive", mat: emissiveAtlas.material, atlasU: emissiveAtlas.register(mat), label: "emissive" };
    if (stable && !(mat as Material & { map?: unknown }).map) {
      return { key: `sig:${mesh.renderOrder}:${matSig(mat)}`, mat, atlasU: null, label: mat.name || mat.type };
    }
    return { key: `ref:${mesh.renderOrder}:${mat.uuid}`, mat, atlasU: null, label: mat.name || mat.uuid.slice(0, 8) };
  };

  // Which square of the works a baked (world-space) piece stands in.
  const sectorOfGeo = (geo: BufferGeometry): string => {
    geo.computeBoundingBox();
    const box = geo.boundingBox;
    if (!box) return "world";
    if (box.max.x - box.min.x > SECTOR_MAX_SPAN_M || box.max.z - box.min.z > SECTOR_MAX_SPAN_M) return "world";
    const cx = Math.floor((box.min.x + box.max.x) / 2 / SECTOR_M);
    const cz = Math.floor((box.min.z + box.max.z) / 2 / SECTOR_M);
    return `${cx}:${cz}`;
  };
  // Meshes per material key, across all squares: a key shared by fewer than two meshes is
  // left alone (nothing to gain), and otherwise every square of it is built, so each source
  // mesh is drawn by batches only, never twice.
  const keySources = new Map<string, Set<Mesh>>();

  for (const [mesh, s] of snaps) {
    if (!isVis(mesh)) continue;
    const mat = mesh.material as Material;
    const stable = matSig(mat) === s.sig0;
    const instMoved = mesh instanceof InstancedMesh && (!s.im0 || !arrMatch(s.im0, mesh.instanceMatrix.array));
    const worldMoved = !arrMatch(s.m0, mesh.matrixWorld.elements);
    if (instMoved) continue;

    if (!worldMoved) {
      const info = classify(mesh, mat, stable);
      const add = (geo: BufferGeometry): void => {
        const bKey = `${info.key}@${sectorOfGeo(geo)}`;
        let b = staticBuckets.get(bKey);
        if (!b) { b = { mat: info.mat, renderOrder: mesh.renderOrder, label: info.label, baseKey: info.key, geos: [], srcs: new Set() }; staticBuckets.set(bKey, b); }
        b.geos.push(geo);
        b.srcs.add(mesh);
        keySources.set(info.key, (keySources.get(info.key) ?? new Set<Mesh>()).add(mesh));
      };
      if (mesh instanceof InstancedMesh) {
        for (let i = 0; i < mesh.count; i += 1) {
          mesh.getMatrixAt(i, _mA);
          _mB.multiplyMatrices(mesh.matrixWorld, _mA);
          const geo = bakeGeo(mesh.geometry, _mB, info.atlasU, null, mat.vertexColors);
          if (geo) add(geo);
        }
      } else {
        const geo = bakeGeo(mesh.geometry, mesh.matrixWorld, info.atlasU, null, mat.vertexColors);
        if (geo) add(geo);
      }
      continue;
    }

    let rigidRoot: Object3D = mesh;
    for (let p = mesh.parent; p && p !== scene; p = p.parent) {
      const pm0 = s.ancM0.get(p);
      if (!pm0 || arrMatch(pm0, p.matrixWorld.elements)) continue;
      _inv.fromArray(pm0).invert();
      _mA.fromArray(s.m0).premultiply(_inv);
      _inv.copy(p.matrixWorld).invert();
      _mB.multiplyMatrices(_inv, mesh.matrixWorld);
      if (arrMatch(_mA.elements, _mB.elements)) rigidRoot = p;
    }

    const info = classify(mesh, mat, stable);
    let sb = skinnedBuckets.get(info.key);
    if (!sb) { sb = { mat: info.mat, renderOrder: mesh.renderOrder, label: info.label, boneMap: new Map(), roots: [], geos: [], srcs: new Set() }; skinnedBuckets.set(info.key, sb); }
    let boneIdx = sb.boneMap.get(rigidRoot);
    if (boneIdx === undefined) { boneIdx = sb.roots.length; sb.boneMap.set(rigidRoot, boneIdx); sb.roots.push(rigidRoot); }

    _inv.copy(rigidRoot.matrixWorld).invert();
    _mB.multiplyMatrices(_inv, mesh.matrixWorld);
    if (mesh instanceof InstancedMesh) {
      for (let i = 0; i < mesh.count; i += 1) {
        mesh.getMatrixAt(i, _mA);
        _mA.premultiply(_mB);
        const geo = bakeGeo(mesh.geometry, _mA, info.atlasU, boneIdx, mat.vertexColors);
        if (geo) { sb.geos.push(geo); sb.srcs.add(mesh); }
      }
    } else {
      const geo = bakeGeo(mesh.geometry, _mB, info.atlasU, boneIdx, mat.vertexColors);
      if (geo) { sb.geos.push(geo); sb.srcs.add(mesh); }
    }
  }

  const group = new Group();
  group.name = "static-scene-batches";
  const ownedGeos: BufferGeometry[] = [];
  const ownedSkeletons: Skeleton[] = [];
  const dynamicBones: Array<{ root: Object3D; bone: Bone }> = [];
  const hiddenSources = new Set<Mesh>();
  let mergedDrawCalls = 0;

  for (const b of staticBuckets.values()) {
    if ((keySources.get(b.baseKey)?.size ?? 0) < 2 || b.geos.length === 0) {
      for (const g of b.geos) g.dispose();
      continue;
    }
    const merged = b.geos.length === 1 ? b.geos[0] : mergeGeometries(b.geos, false);
    if (b.geos.length > 1) for (const g of b.geos) g.dispose();
    if (!merged) continue;
    merged.computeBoundingBox();
    merged.computeBoundingSphere();
    ownedGeos.push(merged);
    const m = new Mesh(merged, b.mat);
    m.name = `static-batch:${b.label}`;
    m.renderOrder = b.renderOrder;
    // Each batch covers one square of the works, so the view skips the squares behind it.
    m.frustumCulled = true;
    m.matrixAutoUpdate = false;
    m.updateMatrix();
    group.add(m);
    mergedDrawCalls += 1;
    for (const src of b.srcs) { src.visible = false; src.userData.staticBatched = true; hiddenSources.add(src); }
  }

  for (const sb of skinnedBuckets.values()) {
    if (sb.srcs.size < 2 || sb.geos.length === 0) {
      for (const g of sb.geos) g.dispose();
      continue;
    }
    const merged = sb.geos.length === 1 ? sb.geos[0] : mergeGeometries(sb.geos, false);
    if (sb.geos.length > 1) for (const g of sb.geos) g.dispose();
    if (!merged) continue;
    merged.computeBoundingBox();
    merged.computeBoundingSphere();
    ownedGeos.push(merged);

    const bones: Bone[] = [];
    const inverses: Matrix4[] = [];
    for (const root of sb.roots) {
      const bone = new Bone();
      bone.matrixAutoUpdate = false;
      bone.matrixWorld.copy(root.matrixWorld);
      bones.push(bone);
      inverses.push(new Matrix4());
      dynamicBones.push({ root, bone });
    }
    const skeleton = new Skeleton(bones, inverses);
    ownedSkeletons.push(skeleton);
    const sm = new SkinnedMesh(merged, sb.mat);
    sm.name = `rigid-batch:${sb.label}`;
    sm.renderOrder = sb.renderOrder;
    sm.frustumCulled = false;
    sm.matrixAutoUpdate = false;
    sm.updateMatrix();
    sm.bind(skeleton, new Matrix4());
    group.add(sm);
    mergedDrawCalls += 1;

    for (const src of sb.srcs) { src.visible = false; src.userData.staticBatched = true; hiddenSources.add(src); }
  }

  return {
    group,
    mergedDrawCalls,
    sourceMeshesHidden: hiddenSources.size,
    syncDynamic(): void {
      for (let i = 0; i < dynamicBones.length; i += 1) {
        const entry = dynamicBones[i];
        entry.root.updateWorldMatrix(true, false);
        entry.bone.matrixWorld.copy(entry.root.matrixWorld);
      }
    },
    dispose(): void {
      for (const sk of ownedSkeletons) sk.dispose();
      ownedSkeletons.length = 0;
      dynamicBones.length = 0;
      for (const g of ownedGeos) g.dispose();
      ownedGeos.length = 0;
      atlas.dispose();
      emissiveAtlas.dispose();
      for (const src of hiddenSources) { src.visible = true; delete src.userData.staticBatched; }
      hiddenSources.clear();
      group.clear();
    },
  };
}
