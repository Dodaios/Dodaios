import {
  BoxGeometry, BufferGeometry, CanvasTexture, CylinderGeometry, Euler, ExtrudeGeometry, Group,
  InstancedMesh, LinearFilter, LinearMipmapLinearFilter, Matrix4, Mesh, MeshStandardMaterial,
  NoColorSpace, Path, Quaternion, RepeatWrapping, Shape, SRGBColorSpace, Vector3, type Material,
} from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";

import { SPECIALIST_WORKSHOP_IDS, type WorkshopId } from "../data/workshopRouter";
import type { GlbKit } from "./glbKit";
import {
  BRIDGE_HALF_W, HUB_DOCK_Y, HUB_WALKWAY_INNER, LEVEL_CROSSING_HALF_W, LEVEL_CROSSING_INNER_R, LEVEL_CROSSING_OUTER_R, HUB_WALKWAY_OUTER, RING_INNER_R, RING_OUTER_R, SHAFT_WALL_RADIUS,
  SOUTH_TRANSFER_BRIDGE_X, SOUTH_TRANSFER_BRIDGE_Z, SOUTH_TRANSFER_R, SOUTH_TRANSFER_Y, SPECIALIST_SITES,
  TRUNK_ANGLES_DEG, WORKSHOP_DECK_HALF_X, WORKSHOP_SITES, bridgeLandX, bridgeLateralZ, siteToWorld,
  ringOuterR, southTransferFrame, type WorkshopSite,
} from "./topology";
import type { Frame, Walk } from "./walk";

/**
 * Walkable Grated Iron Catwalk, Riveted Steel Workshop Deck & Radial Bridge Network (F056).
 *
 * Connects all 9 elevated specialist workshops (`W01`–`W09`) and the Station 9
 * South Overlook transfer down to the central `W10` ring walkway (`R = 13.8..17.2 m, Y = 0`)
 * and South Overseer Overlook (`(0, 0, 15.2)`), registering every walkable surface in `Walk`.
 */

export interface CatwalkNetwork {
  readonly group: Group;
  workshopDeckY(id: WorkshopId): number;
  dispose(): void;
}

type DeckMatKey = "deck" | "iron" | "steel" | "brass" | "bronze" | "lamp";
interface DeckTextures { map: CanvasTexture; bumpMap: CanvasTexture; roughnessMap: CanvasTexture }

const ORIGIN_FRAME: Frame = { x: 0, y: 0, z: 0, yaw: 0 };
const DECK_HALF_X = WORKSHOP_DECK_HALF_X; // 18 m radial span
const DECK_HALF_Z = 7.0; // 14 m tangential span
const DECK_SLAB_H = 0.28;
const DECK_TILE_M = 2.0; // 2 m x 2 m riveted steel diamond-grating plate tile
const PLATFORM_OUTER_R = 57.4;
const PLATFORM_HALF_Z = 4.4;
const RING_SEGMENTS = 36;
const CATWALK_MODULE_LEN = 6.0;
const CATWALK_DECK_LOCAL_Y = 0.956;
const EXPANSION_SEAM = 0.02;
const RAIL_H = 1.02;
const DEG = Math.PI / 180;

const _pos = new Vector3();
const _quat = new Quaternion();
const _scale = new Vector3(1, 1, 1);
const _euler = new Euler();
const _mat = new Matrix4();
const _up = new Vector3(0, 1, 0);

function shortestAngleDelta(fromRad: number, toRad: number): number {
  let d = (toRad - fromRad) % (Math.PI * 2);
  if (d > Math.PI) d -= Math.PI * 2;
  if (d < -Math.PI) d += Math.PI * 2;
  return d;
}

/**
 * Where a person arrives in a workshop: on its deck at the top of the bridge,
 * looking into the workshop. The hub's arrival is the south overlook, looking
 * at the final assembly in the middle of the works.
 */
export function arrivalSpot(id: WorkshopId): { x: number; y: number; z: number; yaw: number } {
  if (id === "w10") return { x: 0, y: 0, z: 16.6, yaw: 0 };
  const site = WORKSHOP_SITES[id];
  const frame: Frame = { x: site.x, y: site.y, z: site.z, yaw: site.yaw };
  const spot = framePoint(frame, DECK_HALF_X - 1.6, 0, bridgeLateralZ(site));
  // Local -X (into the workshop) in world terms; a yaw looks along (-sin, -cos).
  const dx = -Math.cos(site.yaw);
  const dz = Math.sin(site.yaw);
  return { x: spot.x, y: spot.y, z: spot.z, yaw: Math.atan2(-dx, -dz) };
}

function makeFrameMatrix(frame: Frame): Matrix4 {
  _quat.setFromEuler(_euler.set(0, frame.yaw, 0, "YXZ"));
  return new Matrix4().compose(new Vector3(frame.x, frame.y, frame.z), _quat, _scale.set(1, 1, 1));
}

function framePoint(frame: Frame, lx: number, ly: number, lz: number): Vector3 {
  const c = Math.cos(frame.yaw);
  const s = Math.sin(frame.yaw);
  return new Vector3(frame.x + lx * c + lz * s, frame.y + ly, frame.z - lx * s + lz * c);
}

/** BoxGeometry whose face UVs are scaled in world meters (`1 UV = tileSize m`) for crisp tiling. */
function createTiledBox(w: number, h: number, d: number, tileSize = DECK_TILE_M): BoxGeometry {
  const geom = new BoxGeometry(w, h, d);
  const uv = geom.attributes.uv;
  const scales: readonly [number, number][] = [
    [d / tileSize, h / tileSize], [d / tileSize, h / tileSize],
    [w / tileSize, d / tileSize], [w / tileSize, d / tileSize],
    [w / tileSize, h / tileSize], [w / tileSize, h / tileSize],
  ];
  for (let face = 0; face < 6; face += 1) {
    const [su, sv] = scales[face];
    for (let v = 0; v < 4; v += 1) uv.setXY(face * 4 + v, uv.getX(face * 4 + v) * su, uv.getY(face * 4 + v) * sv);
  }
  uv.needsUpdate = true;
  return geom;
}

function configureDeckTexture(canvas: HTMLCanvasElement, srgb: boolean): CanvasTexture {
  const tex = new CanvasTexture(canvas);
  tex.wrapS = tex.wrapT = RepeatWrapping;
  tex.colorSpace = srgb ? SRGBColorSpace : NoColorSpace;
  tex.minFilter = LinearMipmapLinearFilter;
  tex.magFilter = LinearFilter;
  tex.anisotropy = 4;
  return tex;
}

/** Synthesize crisp 512x512 dark oiled riveted steel plate + diamond-tread grating PBR maps. */
function createDeckGratingTextures(): DeckTextures | null {
  if (typeof document === "undefined") return null;
  const size = 512;
  const mk = (): [HTMLCanvasElement, CanvasRenderingContext2D | null] => {
    const c = document.createElement("canvas");
    c.width = c.height = size;
    return [c, c.getContext("2d")];
  };
  const [albedoC, aCtx] = mk();
  const [bumpC, bCtx] = mk();
  const [roughC, rCtx] = mk();
  if (!aCtx || !bCtx || !rCtx) return null;

  aCtx.fillStyle = "#c8d0dc"; aCtx.fillRect(0, 0, size, size);
  bCtx.fillStyle = "#7c7c7c"; bCtx.fillRect(0, 0, size, size);
  rCtx.fillStyle = "#d8d8d8"; rCtx.fillRect(0, 0, size, size);

  for (let y = 0; y < size; y += 4) {
    const s = ((Math.sin(y * 0.37) + Math.cos(y * 1.13)) * 0.5 + 0.5) * 16;
    aCtx.fillStyle = `rgba(40,46,56,${(0.06 + s * 0.004).toFixed(3)})`;
    aCtx.fillRect(0, y, size, 2);
  }

  const panel = size / 2;
  const cell = 32;
  const rivetOffsets = [20, 74, 128, 182, 236];
  const drawRivet = (rx: number, ry: number): void => {
    aCtx.fillStyle = "#4a525e"; aCtx.beginPath(); aCtx.arc(rx, ry, 5.2, 0, Math.PI * 2); aCtx.fill();
    aCtx.fillStyle = "#b6c0ce"; aCtx.beginPath(); aCtx.arc(rx - 0.8, ry - 0.8, 3.6, 0, Math.PI * 2); aCtx.fill();
    bCtx.fillStyle = "#ffffff"; bCtx.beginPath(); bCtx.arc(rx, ry, 4.2, 0, Math.PI * 2); bCtx.fill();
    rCtx.fillStyle = "#bcbcbc"; rCtx.beginPath(); rCtx.arc(rx, ry, 4.2, 0, Math.PI * 2); rCtx.fill();
  };

  for (let py = 0; py < 2; py += 1) {
    for (let px = 0; px < 2; px += 1) {
      const ox = px * panel;
      const oy = py * panel;
      for (let gy = 0; gy < panel; gy += cell) {
        for (let gx = 0; gx < panel; gx += cell) {
          const cx = ox + gx + cell * 0.5;
          const cy = oy + gy + cell * 0.5;
          const ang = ((gx / cell + gy / cell) & 1) === 0 ? Math.PI * 0.25 : -Math.PI * 0.25;
          aCtx.strokeStyle = "rgba(38,44,52,0.52)"; aCtx.lineWidth = 2; aCtx.strokeRect(ox + gx + 1, oy + gy + 1, cell - 2, cell - 2);
          bCtx.strokeStyle = "#484848"; bCtx.lineWidth = 2; bCtx.strokeRect(ox + gx + 1, oy + gy + 1, cell - 2, cell - 2);
          rCtx.strokeStyle = "#fafafa"; rCtx.lineWidth = 2; rCtx.strokeRect(ox + gx + 1, oy + gy + 1, cell - 2, cell - 2);
          for (const [ctx, fill] of [[aCtx, "#b4bcc8"], [bCtx, "#e0e0e0"], [rCtx, "#c4c4c4"]] as const) {
            ctx.save(); ctx.translate(cx, cy); ctx.rotate(ang); ctx.fillStyle = fill;
            for (const off of [-4.5, 4.5]) { ctx.beginPath(); ctx.ellipse(0, off, 10.5, 2.6, 0, 0, Math.PI * 2); ctx.fill(); }
            ctx.restore();
          }
        }
      }
      aCtx.strokeStyle = "#363c46"; aCtx.lineWidth = 7; aCtx.strokeRect(ox + 3.5, oy + 3.5, panel - 7, panel - 7);
      aCtx.strokeStyle = "#dde4ef"; aCtx.lineWidth = 2; aCtx.strokeRect(ox + 8, oy + 8, panel - 16, panel - 16);
      bCtx.strokeStyle = "#181818"; bCtx.lineWidth = 7; bCtx.strokeRect(ox + 3.5, oy + 3.5, panel - 7, panel - 7);
      rCtx.strokeStyle = "#ffffff"; rCtx.lineWidth = 8; rCtx.strokeRect(ox + 3.5, oy + 3.5, panel - 7, panel - 7);
      for (const offset of rivetOffsets) {
        drawRivet(ox + offset, oy + 16);
        drawRivet(ox + offset, oy + panel - 16);
        if (offset > 20 && offset < 236) { drawRivet(ox + 16, oy + offset); drawRivet(ox + panel - 16, oy + offset); }
      }
    }
  }
  return {
    map: configureDeckTexture(albedoC, true),
    bumpMap: configureDeckTexture(bumpC, false),
    roughnessMap: configureDeckTexture(roughC, false),
  };
}

class StaticCollector {
  private readonly buckets = new Map<DeckMatKey, BufferGeometry[]>();

  addMatrix(key: DeckMatKey, geom: BufferGeometry, matrix: Matrix4): void {
    const plain = geom.index ? geom.toNonIndexed() : geom;
    if (plain !== geom) geom.dispose();
    plain.applyMatrix4(matrix);
    for (const attr of Object.keys(plain.attributes)) {
      if (attr !== "position" && attr !== "normal" && attr !== "uv") plain.deleteAttribute(attr);
    }
    const list = this.buckets.get(key);
    if (list) list.push(plain);
    else this.buckets.set(key, [plain]);
  }

  box(key: DeckMatKey, fm: Matrix4, w: number, h: number, d: number, x: number, y: number, z: number): void {
    _mat.makeTranslation(x, y, z).premultiply(fm);
    this.addMatrix(key, key === "deck" ? createTiledBox(w, h, d) : new BoxGeometry(w, h, d), _mat);
  }

  strut(key: DeckMatKey, a: Vector3, b: Vector3, h: number, w: number): void {
    const dx = b.x - a.x; const dy = b.y - a.y; const dz = b.z - a.z;
    const flat = Math.hypot(dx, dz); const len = Math.hypot(flat, dy);
    if (len < 0.05) return;
    _quat.setFromEuler(_euler.set(0, Math.atan2(-dz, dx), Math.atan2(dy, flat), "YXZ"));
    _pos.set((a.x + b.x) * 0.5, (a.y + b.y) * 0.5, (a.z + b.z) * 0.5);
    this.addMatrix(key, new BoxGeometry(len, h, w), _mat.compose(_pos, _quat, _scale.set(1, 1, 1)));
  }

  railing(a: Vector3, b: Vector3): void {
    const len = a.distanceTo(b);
    if (len < 0.35) return;
    const posts = Math.max(1, Math.round(len / 2.2));
    const p = new Vector3();
    for (let i = 0; i <= posts; i += 1) {
      p.lerpVectors(a, b, i / posts);
      this.addMatrix("brass", new CylinderGeometry(0.028, 0.032, RAIL_H, 7), _mat.makeTranslation(p.x, p.y + RAIL_H * 0.5, p.z));
      this.addMatrix("steel", new BoxGeometry(0.11, 0.07, 0.11), _mat.makeTranslation(p.x, p.y + 0.035, p.z));
    }
    this.strut("brass", a.clone().setY(a.y + RAIL_H), b.clone().setY(b.y + RAIL_H), 0.052, 0.052);
    this.strut("steel", a.clone().setY(a.y + RAIL_H * 0.54), b.clone().setY(b.y + RAIL_H * 0.54), 0.034, 0.034);
    this.strut("iron", a.clone().setY(a.y + 0.08), b.clone().setY(b.y + 0.08), 0.14, 0.032);
  }

  bollard(pos: Vector3): void {
    this.addMatrix("bronze", new CylinderGeometry(0.06, 0.09, 1.12, 8), _mat.makeTranslation(pos.x, pos.y + 0.56, pos.z));
    this.addMatrix("lamp", new CylinderGeometry(0.085, 0.075, 0.22, 8), _mat.makeTranslation(pos.x, pos.y + 1.24, pos.z));
    this.addMatrix("brass", new CylinderGeometry(0.04, 0.12, 0.08, 8), _mat.makeTranslation(pos.x, pos.y + 1.38, pos.z));
  }

  build(materials: Record<DeckMatKey, Material>, parent: Group): BufferGeometry[] {
    const owned: BufferGeometry[] = [];
    for (const [key, list] of this.buckets) {
      if (list.length === 0) continue;
      const merged = mergeGeometries(list, false);
      for (const g of list) g.dispose();
      if (!merged) continue;
      merged.computeBoundingBox();
      merged.computeBoundingSphere();
      const mesh = new Mesh(merged, materials[key]);
      mesh.name = `catwalk-static:${key}`;
      mesh.receiveShadow = key !== "lamp";
      parent.add(mesh);
      owned.push(merged);
    }
    this.buckets.clear();
    return owned;
  }
}

function createDeckMaterials(textures: DeckTextures | null): Record<DeckMatKey, MeshStandardMaterial> {
  return {
    deck: new MeshStandardMaterial({
      color: "#1c2128", metalness: 0.55, roughness: 0.72, envMapIntensity: 0.85,
      map: textures?.map ?? null, bumpMap: textures?.bumpMap ?? null,
      bumpScale: textures ? 0.032 : 0, roughnessMap: textures?.roughnessMap ?? null,
    }),
    iron: new MeshStandardMaterial({ color: "#1c2128", metalness: 0.55, roughness: 0.72, envMapIntensity: 0.85 }),
    steel: new MeshStandardMaterial({ color: "#1c2128", metalness: 0.55, roughness: 0.72, envMapIntensity: 0.85 }),
    brass: new MeshStandardMaterial({ color: "#bc8c3e", metalness: 0.84, roughness: 0.36, envMapIntensity: 1.15 }),
    bronze: new MeshStandardMaterial({ color: "#825d2e", metalness: 0.8, roughness: 0.48, envMapIntensity: 1.05 }),
    lamp: new MeshStandardMaterial({
      color: "#ffcf66", emissive: "#ff9e24", emissiveIntensity: 1.75, metalness: 0.1, roughness: 0.2, toneMapped: false,
    }),
  };
}

/** Heavy riveted steel perimeter edge skirt, flange collar, stiffener ribs & under-deck girders (18 m x 14 m). */
function buildSpecialistSkirtGeom(): BufferGeometry {
  const parts: BufferGeometry[] = [];
  const push = (w: number, h: number, d: number, x: number, y: number, z: number): void => {
    const g = new BoxGeometry(w, h, d).toNonIndexed();
    g.translate(x, y, z);
    parts.push(g);
  };
  const skirtH = 0.88; const skirtY = -0.46; const flangeY = -0.96;
  for (const sz of [-1, 1] as const) {
    push(DECK_HALF_X * 2 + 0.04, skirtH, 0.14, 0, skirtY, sz * (DECK_HALF_Z + 0.09));
    push(DECK_HALF_X * 2 + 0.36, 0.1, 0.3, 0, flangeY, sz * (DECK_HALF_Z + 0.14));
    for (let sx = -7.5; sx <= 7.5; sx += 3.0) push(0.14, skirtH - 0.08, 0.1, sx, skirtY, sz * (DECK_HALF_Z + 0.2));
  }
  for (const sx of [-1, 1] as const) {
    push(0.14, skirtH, DECK_HALF_Z * 2 - 0.04, sx * (DECK_HALF_X + 0.09), skirtY, 0);
    push(0.3, 0.1, DECK_HALF_Z * 2 + 0.2, sx * (DECK_HALF_X + 0.14), flangeY, 0);
    for (let sz = -4.5; sz <= 4.5; sz += 3.0) push(0.1, skirtH - 0.08, 0.14, sx * (DECK_HALF_X + 0.2), skirtY, sz);
  }
  for (const sx of [-1, 1] as const) {
    for (const sz of [-1, 1] as const) push(0.34, skirtH + 0.08, 0.34, sx * (DECK_HALF_X + 0.11), skirtY - 0.02, sz * (DECK_HALF_Z + 0.11));
  }
  const girderY = -DECK_SLAB_H - 0.28;
  for (const sz of [-DECK_HALF_Z + 0.34, 0, DECK_HALF_Z - 0.34]) push(DECK_HALF_X * 2 - 0.2, 0.52, 0.34, 0, girderY, sz);
  for (const sx of [-DECK_HALF_X + 0.34, -3.0, 3.0, DECK_HALF_X - 0.34]) push(0.34, 0.48, DECK_HALF_Z * 2 - 0.8, sx, girderY, 0);

  const merged = mergeGeometries(parts, false);
  for (const g of parts) g.dispose();
  if (!merged) return new BoxGeometry(DECK_HALF_X * 2, 0.5, DECK_HALF_Z * 2);
  merged.computeBoundingBox();
  merged.computeBoundingSphere();
  return merged;
}

function addGappedRailing(
  collector: StaticCollector, frame: Frame, isXEdge: boolean, fixedCoord: number,
  minT: number, maxT: number, gaps: readonly (readonly [number, number])[],
): void {
  const sorted = [...gaps].sort((a, b) => a[0] - b[0]);
  let cursor = minT;
  const emit = (t0: number, t1: number): void => {
    if (t1 - t0 < 0.4) return;
    collector.railing(
      isXEdge ? framePoint(frame, fixedCoord, 0, t0) : framePoint(frame, t0, 0, fixedCoord),
      isXEdge ? framePoint(frame, fixedCoord, 0, t1) : framePoint(frame, t1, 0, fixedCoord),
    );
  };
  for (const [g0, g1] of sorted) {
    if (g0 > cursor) emit(cursor, Math.min(g0, maxT));
    cursor = Math.max(cursor, g1);
  }
  if (cursor < maxT) emit(cursor, maxT);
}

/** Build a single watertight extruded annular ring with seamless South Overlook flare & tiled world UVs. */
function buildAnnularRingGeom(rIn: number, rOutBase: number, rOutOverlook: number, depth: number, yTop: number): BufferGeometry {
  const shape = new Shape();
  const southRad = Math.PI * 0.5;
  const radiusAt = (ang: number): number => {
    const d = Math.abs(shortestAngleDelta(ang, southRad));
    if (d >= 24 * DEG) return rOutBase;
    const t = Math.cos((d / (24 * DEG)) * Math.PI * 0.5);
    return rOutBase + (rOutOverlook - rOutBase) * (t * t);
  };
  for (let i = 0; i <= RING_SEGMENTS; i += 1) {
    const a = (i / RING_SEGMENTS) * Math.PI * 2; const r = radiusAt(a);
    if (i === 0) shape.moveTo(Math.cos(a) * r, Math.sin(a) * r);
    else shape.lineTo(Math.cos(a) * r, Math.sin(a) * r);
  }
  const hole = new Path();
  for (let i = 0; i <= RING_SEGMENTS; i += 1) {
    const a = (i / RING_SEGMENTS) * Math.PI * 2;
    if (i === 0) hole.moveTo(Math.cos(a) * rIn, Math.sin(a) * rIn);
    else hole.lineTo(Math.cos(a) * rIn, Math.sin(a) * rIn);
  }
  shape.holes.push(hole);
  const geom = new ExtrudeGeometry(shape, { depth, bevelEnabled: false, curveSegments: 1 });
  geom.rotateX(Math.PI * 0.5);
  geom.translate(0, yTop, 0);
  const uv = geom.attributes.uv;
  if (uv) {
    for (let i = 0; i < uv.count; i += 1) uv.setXY(i, uv.getX(i) / DECK_TILE_M, uv.getY(i) / DECK_TILE_M);
    uv.needsUpdate = true;
  }
  return geom;
}

function appendBridgeSegments(
  p0: Vector3, p1: Vector3, yaw: number, bridgeMatrices: Matrix4[],
  insulatorMatrices: Matrix4[], collector: StaticCollector, hasCatwalkGlb: boolean,
): void {
  const horiz = Math.hypot(p1.x - p0.x, p1.z - p0.z);
  const dy = p1.y - p0.y;
  const totalLen = Math.hypot(horiz, dy);
  const count = Math.max(2, Math.ceil(totalLen / (CATWALK_MODULE_LEN - 0.15)));
  const scaleX = (totalLen / count - EXPANSION_SEAM) / CATWALK_MODULE_LEN;
  const rotQ = new Quaternion().setFromEuler(new Euler(0, yaw, Math.atan2(dy, horiz), "YXZ"));
  const deckDrop = new Matrix4().makeTranslation(0, -CATWALK_DECK_LOCAL_Y, 0);
  const segScale = new Matrix4().makeScale(scaleX, 1, 1);

  for (let i = 0; i < count; i += 1) {
    const mid = new Vector3().lerpVectors(p0, p1, (i + 0.5) / count);
    bridgeMatrices.push(new Matrix4().compose(mid, rotQ, new Vector3(1, 1, 1)).multiply(deckDrop).multiply(segScale));
    if (!hasCatwalkGlb) {
      const s0 = new Vector3().lerpVectors(p0, p1, i / count);
      const s1 = new Vector3().lerpVectors(p0, p1, (i + 1) / count);
      collector.strut("iron", s0.setY(s0.y - 0.1), s1.setY(s1.y - 0.1), 0.18, 2.1);
    }
  }
  const lateral = new Vector3(Math.sin(yaw), 0, Math.cos(yaw));
  for (const anchor of [p0, p1]) {
    for (const side of [-1.18, 1.18]) {
      const iPos = anchor.clone().addScaledVector(lateral, side);
      iPos.y += 1.02;
      insulatorMatrices.push(new Matrix4().compose(iPos, new Quaternion().setFromAxisAngle(_up, yaw), new Vector3(0.82, 0.82, 0.82)));
    }
  }
}

function buildSpecialistDeck(
  site: WorkshopSite, collector: StaticCollector, walk: Walk,
  deckSlabMatrices: Matrix4[], deckSkirtMatrices: Matrix4[],
  bridgeMatrices: Matrix4[], insulatorMatrices: Matrix4[], hasCatwalkGlb: boolean,
): void {
  const frame: Frame = { x: site.x, y: site.y, z: site.z, yaw: site.yaw };
  const fm = makeFrameMatrix(frame);
  const bridgeZ = bridgeLateralZ(site);

  deckSlabMatrices.push(fm.clone().multiply(new Matrix4().makeTranslation(0, -DECK_SLAB_H * 0.5, 0)));
  deckSkirtMatrices.push(fm.clone());

  const wallR = SHAFT_WALL_RADIUS - 4.0;
  for (const sz of [-5.2, 5.2]) {
    const wallAnchor = new Vector3(
      Math.cos(site.angleRad) * wallR + Math.sin(site.yaw) * sz, site.y - 10.5,
      Math.sin(site.angleRad) * wallR + Math.cos(site.yaw) * sz,
    );
    collector.strut("steel", framePoint(frame, -DECK_HALF_X + 0.6, -0.96, sz), wallAnchor, 0.42, 0.34);
    collector.strut("iron", framePoint(frame, 4.5, -0.96, sz), wallAnchor, 0.32, 0.28);
  }

  const platOuterX = site.radius - PLATFORM_OUTER_R;
  const platInnerX = -DECK_HALF_X - 0.18;
  const platLen = platInnerX - platOuterX;
  const platMidX = (platInnerX + platOuterX) * 0.5;
  collector.box("deck", fm, platLen, 0.24, PLATFORM_HALF_Z * 2, platMidX, -0.12, 0);
  collector.box("steel", fm, platLen + 0.08, 0.56, PLATFORM_HALF_Z * 2 + 0.14, platMidX, -0.54, 0);
  collector.box("brass", fm, 0.12, 0.06, PLATFORM_HALF_Z * 2 - 0.1, platOuterX - 0.08, -0.03, 0);
  for (const sz of [-PLATFORM_HALF_Z + 0.35, PLATFORM_HALF_Z - 0.35]) collector.bollard(framePoint(frame, platOuterX + 0.4, 0, sz));

  addGappedRailing(collector, frame, true, DECK_HALF_X - 0.08, -DECK_HALF_Z + 0.1, DECK_HALF_Z - 0.1, [[-2.2, 2.2], [bridgeZ - 1.25, bridgeZ + 1.25]]);
  addGappedRailing(collector, frame, true, -DECK_HALF_X + 0.08, -DECK_HALF_Z + 0.1, DECK_HALF_Z - 0.1, [[-PLATFORM_HALF_Z + 0.1, PLATFORM_HALF_Z - 0.1]]);
  addGappedRailing(collector, frame, false, -DECK_HALF_Z + 0.08, -DECK_HALF_X + 0.1, DECK_HALF_X - 0.1, []);
  addGappedRailing(collector, frame, false, DECK_HALF_Z - 0.08, -DECK_HALF_X + 0.1, DECK_HALF_X - 0.1, []);
  for (const sz of [-PLATFORM_HALF_Z + 0.08, PLATFORM_HALF_Z - 0.08]) {
    collector.railing(framePoint(frame, platOuterX + 0.15, 0, sz), framePoint(frame, platInnerX - 0.05, 0, sz));
    const corner = framePoint(frame, -DECK_HALF_X + 0.25, RAIL_H, Math.sign(sz) * (DECK_HALF_Z - 0.25));
    insulatorMatrices.push(new Matrix4().compose(corner, new Quaternion().setFromAxisAngle(_up, site.yaw), new Vector3(0.85, 0.85, 0.85)));
  }

  const bridgeEndX = bridgeLandX(frame, site.radius, bridgeZ);
  appendBridgeSegments(
    framePoint(frame, DECK_HALF_X, 0, bridgeZ), framePoint(frame, bridgeEndX, -site.y, bridgeZ),
    site.yaw, bridgeMatrices, insulatorMatrices, collector, hasCatwalkGlb,
  );
  walk.deck(frame, -DECK_HALF_X - 0.25, DECK_HALF_X + 0.2, -DECK_HALF_Z, DECK_HALF_Z, 0, `${site.id}:deck`);
  walk.deck(frame, platOuterX - 0.2, -DECK_HALF_X + 0.4, -PLATFORM_HALF_Z, PLATFORM_HALF_Z, 0, `${site.id}:platform`);
  walk.ramp(frame, DECK_HALF_X, bridgeEndX, bridgeZ - BRIDGE_HALF_W, bridgeZ + BRIDGE_HALF_W, 0, -site.y, `${site.id}:bridge`);
  walk.deck(frame, bridgeEndX - 0.15, bridgeEndX + 1.0, bridgeZ - BRIDGE_HALF_W, bridgeZ + BRIDGE_HALF_W, -site.y, `${site.id}:bridge`);
}

function buildSouthTransferStation(
  collector: StaticCollector, walk: Walk, bridgeMatrices: Matrix4[], insulatorMatrices: Matrix4[], hasCatwalkGlb: boolean,
): void {
  const frame: Frame = southTransferFrame();
  const fm = makeFrameMatrix(frame);
  collector.box("deck", fm, 3.6, 0.26, 8.4, 0, -0.13, 0);
  collector.box("steel", fm, 3.74, 0.58, 8.54, 0, -0.57, 0);
  collector.box("brass", fm, 0.12, 0.06, 8.2, -1.94, -0.03, 0);
  for (const sz of [-3.9, 3.9]) {
    collector.bollard(framePoint(frame, -1.4, 0, sz));
    collector.railing(framePoint(frame, -1.7, 0, sz), framePoint(frame, 1.7, 0, sz));
  }
  const bridgeZ = SOUTH_TRANSFER_BRIDGE_Z;
  addGappedRailing(collector, frame, true, 1.72, -4.1, 4.1, [[bridgeZ - 1.25, bridgeZ + 1.25]]);
  const bridgeEndX = bridgeLandX(frame, SOUTH_TRANSFER_R, bridgeZ);
  appendBridgeSegments(
    framePoint(frame, SOUTH_TRANSFER_BRIDGE_X, 0, bridgeZ), framePoint(frame, bridgeEndX, -SOUTH_TRANSFER_Y, bridgeZ),
    frame.yaw, bridgeMatrices, insulatorMatrices, collector, hasCatwalkGlb,
  );
  walk.deck(frame, -1.9, 2.0, -4.2, 4.2, 0, "w10:platform");
  walk.ramp(frame, SOUTH_TRANSFER_BRIDGE_X, bridgeEndX, bridgeZ - BRIDGE_HALF_W, bridgeZ + BRIDGE_HALF_W, 0, -SOUTH_TRANSFER_Y, "w10:bridge");
  walk.deck(frame, bridgeEndX - 0.15, bridgeEndX + 1.0, bridgeZ - BRIDGE_HALF_W, bridgeZ + BRIDGE_HALF_W, -SOUTH_TRANSFER_Y, "w10:bridge");
}

/**
 * The four rail trunks cross the ring walkway at grade. Each crossing is a flush plate with
 * the rails set in it, so a person steps across; the sleds give way to anyone on the rails
 * (see `OrderFlowSystem`), and signal posts on the outer edge mark the crossing.
 */
function buildLevelCrossings(collector: StaticCollector, walk: Walk): void {
  const len = LEVEL_CROSSING_OUTER_R - LEVEL_CROSSING_INNER_R;
  const W = LEVEL_CROSSING_HALF_W;
  const top = HUB_DOCK_Y;
  for (const deg of TRUNK_ANGLES_DEG) {
    const theta = deg * DEG;
    // Local +X runs radially inward from the crossing's outer end; local Z along the ring.
    const frame: Frame = {
      x: Math.cos(theta) * LEVEL_CROSSING_OUTER_R, y: 0, z: Math.sin(theta) * LEVEL_CROSSING_OUTER_R,
      yaw: Math.atan2(Math.sin(theta), -Math.cos(theta)),
    };
    const fm = makeFrameMatrix(frame);
    collector.box("deck", fm, len, top, 2 * W, len / 2, top / 2, 0);
    for (const sz of [-1, 1]) {
      collector.box("brass", fm, len, 0.05, 0.1, len / 2, top + 0.005, sz * (W - 0.05));
      collector.box("steel", fm, len, 0.05, 0.1, len / 2, top, sz * 0.75);
      const foot = framePoint(frame, 0.45, 0, sz * (W + 0.45));
      const head = framePoint(frame, 0.45, 1.9, sz * (W + 0.45));
      collector.strut("iron", foot, head, 0.12, 0.12);
      collector.box("lamp", makeFrameMatrix({ x: head.x, y: head.y, z: head.z, yaw: frame.yaw }), 0.22, 0.3, 0.22, 0, 0.12, 0);
    }
    walk.deck(frame, 0, len, -W, W, top, "w10:crossing");
  }
}

function buildW10RingAndOverlook(collector: StaticCollector, walk: Walk, insulatorMatrices: Matrix4[]): void {
  const identity = new Matrix4();
  collector.addMatrix("deck", buildAnnularRingGeom(RING_INNER_R, RING_OUTER_R, 19.6, 0.26, 0), identity);
  collector.addMatrix("steel", buildAnnularRingGeom(RING_INNER_R - 0.1, RING_OUTER_R + 0.12, 19.72, 0.62, -0.28), identity);
  collector.addMatrix("bronze", buildAnnularRingGeom(RING_INNER_R - 0.16, RING_OUTER_R + 0.18, 19.78, 0.1, -0.92), identity);

  const outerGapAngles: number[] = TRUNK_ANGLES_DEG.map((d) => d * DEG);
  for (const site of SPECIALIST_SITES) {
    const bz = bridgeLateralZ(site);
    const pt = siteToWorld(site, bridgeLandX({ x: site.x, y: site.y, z: site.z, yaw: site.yaw }, site.radius, bz), -site.y, bz);
    outerGapAngles.push(Math.atan2(pt.z, pt.x));
  }
  const tFrame: Frame = southTransferFrame();
  const tPt = framePoint(tFrame, bridgeLandX(tFrame, SOUTH_TRANSFER_R, SOUTH_TRANSFER_BRIDGE_Z), -SOUTH_TRANSFER_Y, SOUTH_TRANSFER_BRIDGE_Z);
  outerGapAngles.push(Math.atan2(tPt.z, tPt.x));

  const trunkRads = TRUNK_ANGLES_DEG.map((d) => d * DEG);
  const southRad = Math.PI * 0.5;
  const near = (ang: number, list: readonly number[], tol: number): boolean => list.some((g) => Math.abs(shortestAngleDelta(ang, g)) < tol);
  const outerRAt = ringOuterR;

  for (let i = 0; i < RING_SEGMENTS; i += 1) {
    const a0 = (i / RING_SEGMENTS) * Math.PI * 2;
    const a1 = ((i + 1) / RING_SEGMENTS) * Math.PI * 2;
    const mid = (a0 + a1) * 0.5;
    const rOut0 = outerRAt(a0); const rOut1 = outerRAt(a1); const rOutM = outerRAt(mid);
    const segYaw = Math.atan2(Math.sin(mid), -Math.cos(mid));
    const isOverlookArc = Math.abs(shortestAngleDelta(mid, southRad)) < 20 * DEG;

    if (i % 3 === 0) {
      collector.strut(
        "steel",
        new Vector3(Math.cos(mid) * (rOutM - 0.5), -0.98, Math.sin(mid) * (rOutM - 0.5)),
        new Vector3(Math.cos(mid) * (RING_INNER_R - 0.8), -4.4, Math.sin(mid) * (RING_INNER_R - 0.8)), 0.34, 0.28,
      );
    }
    if (!near(mid, outerGapAngles, 8.5 * DEG)) {
      collector.railing(new Vector3(Math.cos(a0) * (rOut0 - 0.12), 0, Math.sin(a0) * (rOut0 - 0.12)), new Vector3(Math.cos(a1) * (rOut1 - 0.12), 0, Math.sin(a1) * (rOut1 - 0.12)));
    }
    if (!near(mid, trunkRads, 10 * DEG) && !isOverlookArc) {
      collector.railing(new Vector3(Math.cos(a0) * (RING_INNER_R + 0.12), 0, Math.sin(a0) * (RING_INNER_R + 0.12)), new Vector3(Math.cos(a1) * (RING_INNER_R + 0.12), 0, Math.sin(a1) * (RING_INNER_R + 0.12)));
    }
    if (i % 6 === 0 && !near(mid, outerGapAngles, 8 * DEG)) {
      collector.bollard(new Vector3(Math.cos(mid) * (rOutM - 0.3), 0, Math.sin(mid) * (rOutM - 0.3)));
    } else if (i % 6 === 3 && !near(mid, outerGapAngles, 8 * DEG)) {
      const iPos = new Vector3(Math.cos(mid) * (rOutM - 0.12), RAIL_H + 0.03, Math.sin(mid) * (rOutM - 0.12));
      insulatorMatrices.push(new Matrix4().compose(iPos, new Quaternion().setFromAxisAngle(_up, segYaw), new Vector3(0.75, 0.75, 0.75)));
    }
    const walkR = (HUB_WALKWAY_INNER + HUB_WALKWAY_OUTER) * 0.5;
    walk.deck({ x: Math.cos(mid) * walkR, y: 0, z: Math.sin(mid) * walkR, yaw: segYaw }, -1.85, 1.85, -1.85, 1.85, 0, "w10:ring");
  }
  collector.bollard(new Vector3(-3.8, 0, 18.4));
  collector.bollard(new Vector3(3.8, 0, 18.4));
  walk.deck(ORIGIN_FRAME, -4.1, 4.1, 13.8, 19.3, 0, "w10:overlook");
}

function stampDeckInstanced(name: string, geom: BufferGeometry, mat: Material, matrices: readonly Matrix4[], parent: Group): InstancedMesh {
  const inst = new InstancedMesh(geom, mat, matrices.length);
  inst.name = name;
  inst.receiveShadow = true;
  for (let i = 0; i < matrices.length; i += 1) inst.setMatrixAt(i, matrices[i]);
  inst.instanceMatrix.needsUpdate = true;
  inst.computeBoundingBox();
  inst.computeBoundingSphere();
  parent.add(inst);
  return inst;
}

export function buildCatwalkNetwork(kit: GlbKit, walk: Walk): CatwalkNetwork {
  const group = new Group();
  group.name = "catwalk-network";

  const textures = createDeckGratingTextures();
  const materials = createDeckMaterials(textures);
  const collector = new StaticCollector();
  const deckSlabMatrices: Matrix4[] = [];
  const deckSkirtMatrices: Matrix4[] = [];
  const bridgeMatrices: Matrix4[] = [];
  const insulatorMatrices: Matrix4[] = [];
  const hasCatwalkGlb = kit.has("catwalk_module");

  for (const id of SPECIALIST_WORKSHOP_IDS) {
    buildSpecialistDeck(WORKSHOP_SITES[id], collector, walk, deckSlabMatrices, deckSkirtMatrices, bridgeMatrices, insulatorMatrices, hasCatwalkGlb);
  }
  buildSouthTransferStation(collector, walk, bridgeMatrices, insulatorMatrices, hasCatwalkGlb);
  buildW10RingAndOverlook(collector, walk, insulatorMatrices);
  buildLevelCrossings(collector, walk);

  const ownedGeometries = collector.build(materials, group);
  const ownedInstanced: InstancedMesh[] = [];
  if (deckSlabMatrices.length > 0) {
    const slabGeom = createTiledBox(DECK_HALF_X * 2, DECK_SLAB_H, DECK_HALF_Z * 2);
    const skirtGeom = buildSpecialistSkirtGeom();
    ownedGeometries.push(slabGeom, skirtGeom);
    ownedInstanced.push(
      stampDeckInstanced("catwalk-deck-slabs", slabGeom, materials.deck, deckSlabMatrices, group),
      stampDeckInstanced("catwalk-deck-skirts", skirtGeom, materials.steel, deckSkirtMatrices, group),
    );
  }
  const ownedMaterials: Material[] = Object.values(materials);
  const bridgeMeshes = kit.stampInstanced("catwalk_module", bridgeMatrices, group, "catwalk-bridges");
  for (const mesh of bridgeMeshes) {
    const raw = Array.isArray(mesh.material) ? mesh.material[0] : mesh.material;
    if (!(raw instanceof MeshStandardMaterial)) continue;
    if (raw.transparent || (raw.emissiveIntensity > 0.1 && raw.emissive.getHex() !== 0)) continue;
    const bridgeMat = raw.clone();
    bridgeMat.name = "catwalk-bridge-grating";
    bridgeMat.metalness = 0.55;
    bridgeMat.roughness = 0.72;
    bridgeMat.roughnessMap = null;
    bridgeMat.metalnessMap = null;
    bridgeMat.envMapIntensity = 0.72;
    bridgeMat.color.set(bridgeMat.map ? "#8e96a2" : "#1c2128");
    bridgeMat.needsUpdate = true;
    mesh.material = bridgeMat;
    ownedMaterials.push(bridgeMat);
  }
  kit.stampInstanced("insulator_turquoise", insulatorMatrices, group, "catwalk-insulators");

  return {
    group,
    workshopDeckY: (id: WorkshopId) => WORKSHOP_SITES[id].y,
    dispose: () => {
      for (const inst of ownedInstanced) inst.dispose();
      for (const geom of ownedGeometries) geom.dispose();
      for (const mat of ownedMaterials) mat.dispose();
      if (textures) { textures.map.dispose(); textures.bumpMap.dispose(); textures.roughnessMap.dispose(); }
    },
  };
}
