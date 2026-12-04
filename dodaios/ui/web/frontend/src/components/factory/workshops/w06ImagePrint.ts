import {
  BoxGeometry, CanvasTexture, Color, CylinderGeometry, Group, InstancedMesh, Matrix4, Mesh,
  MeshStandardMaterial, Object3D, PlaneGeometry, Quaternion, SRGBColorSpace, TorusGeometry, Vector3,
  type BufferGeometry, type Material, type Texture,
} from "three";

import type { FactoryOrder } from "../data/orders";
import type { OrderWorkshopRouting } from "../data/workshopRouter";
import type { Say } from "../line/plateArt";
import type { GlbKit } from "../world/glbKit";
import { siteToWorld, type WorkshopSite } from "../world/topology";
import type { WorkshopModule, WorkshopUpdateContext } from "./types";

const PRESS_X = 0.6;
const PRESS_Y = 0.2;
const PRESS_Z = 0.4;
const BED_ART_Y = 1.045; // +0.041 m above highest bed brass strip (1.004 m) & +0.065 m above iron grid
const MUSE_X = -1.15;
const MUSE_BASE_Y = 2.38; // Face sits near y=4.15 m, hoppers 4.7..5.8 m, nozzles 2.68..3.1 m
const MUSE_Z = -0.65;
const MUSE_YAW = 0.34; // Faces down-right across the sunset mosaic press bed and toward the +Z hero camera
const REAR_GANTRY_Z = -4.35; // Strictly far rear (z < -3.0), 100% clear of hero sightline
const ROLLER_BASE_X = 1.56; // Secondary burnish roller clear of the main GLB press roller & mosaic center
const STILL_TIME = 1.6;
const GRID_N = 36;
const TILE_COLORS: readonly number[] = [0xd63624, 0xf29a1e, 0xece3cf, 0x245ad6, 0x22b8ad];

function hash01(seed: number): number {
  const s = Math.sin(seed * 127.1 + 311.7) * 43758.5453123;
  return s - Math.floor(s);
}

function clampByte(v: number): number {
  return Math.max(0, Math.min(255, Math.round(v)));
}

function drawGlazedTessera(
  ctx: CanvasRenderingContext2D,
  x: number, y: number, w: number, h: number,
  r: number, g: number, b: number, jitter: number,
): void {
  const pad = Math.max(1.2, w * 0.085);
  const tx = x + pad;
  const ty = y + pad;
  const tw = Math.max(1, w - pad * 2);
  const th = Math.max(1, h - pad * 2);
  const d = (jitter - 0.5) * 24;

  ctx.fillStyle = `rgb(${clampByte(r + d)},${clampByte(g + d * 0.85)},${clampByte(b + d * 0.7)})`;
  ctx.fillRect(tx, ty, tw, th);
  ctx.fillStyle = `rgba(255,248,225,${0.18 + jitter * 0.1})`;
  ctx.fillRect(tx, ty, tw, Math.max(1, th * 0.2));
  ctx.fillStyle = "rgba(10,8,6,0.28)";
  ctx.fillRect(tx, ty + th * 0.8, tw, Math.max(1, th * 0.2));
}

/**
 * Renders the iconic blazing amber sun over cobalt snow-capped mountains and
 * turquoise lake reflection from `06-Bilddruckerei.png` as glazed ceramic tesserae.
 */
function paintDefaultLandscapeMosaic(canvas: HTMLCanvasElement): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const size = canvas.width;
  const cell = size / GRID_N;
  ctx.fillStyle = "#14100c";
  ctx.fillRect(0, 0, size, size);

  for (let row = 0; row < GRID_N; row += 1) {
    const v = (row + 0.5) / GRID_N;
    for (let col = 0; col < GRID_N; col += 1) {
      const u = (col + 0.5) / GRID_N;
      const jit = hash01(row * 41.3 + col * 19.7);

      const mtnTop = Math.min(
        0.42 - 0.16 * Math.exp(-Math.pow((u - 0.25) / 0.12, 2)),
        0.44 - 0.14 * Math.exp(-Math.pow((u - 0.76) / 0.13, 2)),
        0.46 - 0.09 * Math.exp(-Math.pow((u - 0.52) / 0.18, 2)),
      ) + 0.015 * Math.sin(u * 38.0);
      const hillTop = 0.54 + 0.03 * Math.sin(u * 9.5 + 0.7);
      const lakeTop = 0.64 + 0.015 * Math.cos(u * 7.0);
      const shoreTop = 0.84 - 0.07 * Math.exp(-Math.pow((u - 0.18) / 0.22, 2));
      const sunDist = Math.hypot((u - 0.5) * 1.12, v - 0.27);

      let r = 218;
      let g = 82;
      let b = 20;

      if (v < mtnTop) {
        if (sunDist < 0.18) {
          const core = 1.0 - sunDist / 0.18;
          r = 255; g = 166 + core * 68; b = 22 + core * 48;
        } else {
          const glow = Math.max(0, 1.0 - sunDist * 1.65);
          r = 184 + glow * 68; g = 46 + glow * 88; b = 18 + glow * 22;
        }
      } else if (v < hillTop) {
        if (v < mtnTop + 0.055 && Math.sin(u * 29.0 + row * 0.4) > -0.15) {
          r = 240; g = 228; b = 200;
        } else {
          const ridge = 0.5 + 0.5 * Math.sin(u * 22.0 + v * 12.0);
          r = 18 + ridge * 28; g = 62 + ridge * 56; b = 168 + ridge * 72;
        }
      } else if (v < lakeTop) {
        const pine = u < 0.34 && v > hillTop + 0.015 && hash01(col * 7.3 + Math.floor(v * 14) * 3.1) > 0.55;
        if (pine) { r = 18; g = 68; b = 46; }
        else { r = 20 + jit * 20; g = 154 + jit * 44; b = 152 + jit * 36; }
      } else if (v < shoreTop) {
        const spread = 0.07 + (v - lakeTop) * 0.48;
        const refl = Math.exp(-Math.pow((u - 0.5) / spread, 2)) * (0.62 + 0.38 * Math.sin(row * 2.1 + col * 0.6));
        if (refl > 0.34) { r = 250; g = 148 + refl * 74; b = 26 + refl * 30; }
        else { r = 18 + jit * 18; g = 78 + jit * 48; b = 182 + jit * 44; }
      } else {
        const rockSel = Math.floor(jit * 3);
        if (rockSel === 0) { r = 56; g = 138; b = 96; }
        else if (rockSel === 1) { r = 166; g = 118; b = 52; }
        else { r = 46; g = 88; b = 154; }
      }
      drawGlazedTessera(ctx, col * cell, row * cell, cell, cell, r, g, b, jit);
    }
  }
}

/** Quantizes a real loaded `ArtifactKind === "image"` into gleaming glazed ceramic tesserae. */
function quantizeImageToMosaic(canvas: HTMLCanvasElement, img: HTMLImageElement, srcUrl: string): boolean {
  const ctx = canvas.getContext("2d");
  if (!ctx || typeof document === "undefined") return false;
  const sample = document.createElement("canvas");
  sample.width = GRID_N;
  sample.height = GRID_N;
  const sCtx = sample.getContext("2d");
  if (!sCtx) return false;

  const isSvg = srcUrl.startsWith("data:image/svg") || /\.svg(?:$|\?)/i.test(srcUrl);
  const iw = img.naturalWidth || img.width;
  const ih = img.naturalHeight || img.height;

  // Use 5-arg drawImage for SVGs (Chromium 9-arg source-rect cropping fails on viewBox-only SVGs)
  if (isSvg || iw <= 0 || ih <= 0) {
    sCtx.drawImage(img, 0, 0, GRID_N, GRID_N);
  } else {
    const side = Math.min(iw, ih);
    sCtx.drawImage(img, (iw - side) * 0.5, (ih - side) * 0.5, side, side, 0, 0, GRID_N, GRID_N);
  }

  let pixels: Uint8ClampedArray;
  try {
    pixels = sCtx.getImageData(0, 0, GRID_N, GRID_N).data;
  } catch {
    return false;
  }

  // Reject blank/transparent rasterizations so the vibrant default sunset mosaic is never wiped black
  const totalPixels = GRID_N * GRID_N;
  let opaqueCount = 0;
  let lumSum = 0;
  for (let i = 0; i < totalPixels; i += 1) {
    const idx = i * 4;
    if (pixels[idx + 3] > 24) {
      opaqueCount += 1;
      lumSum += (pixels[idx] + pixels[idx + 1] + pixels[idx + 2]) / 3;
    }
  }
  if (opaqueCount < totalPixels * 0.2 || lumSum / Math.max(1, opaqueCount) < 14) {
    return false;
  }

  const size = canvas.width;
  const cell = size / GRID_N;
  ctx.fillStyle = "#14100c";
  ctx.fillRect(0, 0, size, size);

  for (let row = 0; row < GRID_N; row += 1) {
    for (let col = 0; col < GRID_N; col += 1) {
      const idx = (row * GRID_N + col) * 4;
      const r = pixels[idx];
      const g = pixels[idx + 1];
      const b = pixels[idx + 2];
      const avg = (r + g + b) / 3;
      const jit = hash01(row * 31.1 + col * 17.3);
      drawGlazedTessera(
        ctx, col * cell, row * cell, cell, cell,
        avg + (r - avg) * 1.26, avg + (g - avg) * 1.26, avg + (b - avg) * 1.26, jit,
      );
    }
  }
  return true;
}

function buildAnimatedRollerCarriage(
  brassMat: Material,
  brightBrassMat: Material,
  ironMat: Material,
  steelMat: Material,
  geoms: BufferGeometry[],
): { carriage: Group; drum: Group } {
  const carriage = new Group();
  const drum = new Group();
  drum.position.set(0, 1.46, 0);

  const drumG = new CylinderGeometry(0.32, 0.32, 3.18, 24);
  const ringG = new TorusGeometry(0.33, 0.028, 10, 24);
  const axleG = new CylinderGeometry(0.085, 0.085, 4.1, 14);
  const gearG = new CylinderGeometry(0.36, 0.36, 0.1, 16);
  const cheekG = new BoxGeometry(0.54, 0.56, 0.24);
  geoms.push(drumG, ringG, axleG, gearG, cheekG);

  const cyl = new Mesh(drumG, brassMat);
  cyl.rotation.x = Math.PI * 0.5;
  const axle = new Mesh(axleG, steelMat);
  axle.rotation.x = Math.PI * 0.5;
  drum.add(cyl, axle);

  for (const rz of [-1.42, -0.7, 0, 0.7, 1.42]) {
    const ring = new Mesh(ringG, brightBrassMat);
    ring.position.set(0, 0, rz);
    drum.add(ring);
  }
  for (const sz of [-1.96, 1.96]) {
    const gear = new Mesh(gearG, brightBrassMat);
    gear.rotation.x = Math.PI * 0.5;
    gear.position.set(0, 0, sz);
    drum.add(gear);

    const cheek = new Mesh(cheekG, ironMat);
    cheek.position.set(0, 1.46, sz * 0.89);
    carriage.add(cheek);
  }
  carriage.add(drum);
  return { carriage, drum };
}

/** Instanced slim dark flanged H-beam steel stanchions with bolted base plates & mid-collars. */
function buildFlangedStanchions(
  coords: readonly (readonly [number, number])[],
  height: number,
  darkSteelMat: Material,
  brassMat: Material,
  geoms: BufferGeometry[],
  instList: InstancedMesh[],
  parent: Object3D,
): void {
  const n = coords.length;
  const webG = new BoxGeometry(0.1, height, 0.22);
  const flangeG = new BoxGeometry(0.24, height, 0.045);
  const baseG = new BoxGeometry(0.42, 0.12, 0.42);
  const collarG = new BoxGeometry(0.3, 0.14, 0.3);
  geoms.push(webG, flangeG, baseG, collarG);

  const webs = new InstancedMesh(webG, darkSteelMat, n);
  const flanges = new InstancedMesh(flangeG, darkSteelMat, n * 2);
  const bases = new InstancedMesh(baseG, brassMat, n);
  const collars = new InstancedMesh(collarG, brassMat, n * 2);
  const m = new Matrix4();
  const midY = height * 0.5;

  for (let i = 0; i < n; i += 1) {
    const [sx, sz] = coords[i];
    webs.setMatrixAt(i, m.makeTranslation(sx, midY, sz));
    flanges.setMatrixAt(i * 2, m.makeTranslation(sx, midY, sz - 0.1));
    flanges.setMatrixAt(i * 2 + 1, m.makeTranslation(sx, midY, sz + 0.1));
    bases.setMatrixAt(i, m.makeTranslation(sx, 0.06, sz));
    collars.setMatrixAt(i * 2, m.makeTranslation(sx, height * 0.36, sz));
    collars.setMatrixAt(i * 2 + 1, m.makeTranslation(sx, height * 0.72, sz));
  }
  webs.instanceMatrix.needsUpdate = true;
  flanges.instanceMatrix.needsUpdate = true;
  bases.instanceMatrix.needsUpdate = true;
  collars.instanceMatrix.needsUpdate = true;
  instList.push(webs, flanges, bases, collars);
  parent.add(webs, flanges, bases, collars);
}

/**
 * Workshop 06 — Image Printing Works (`06-Bilddruckerei.png`, F071 & F072).
 * Monumental porcelain-mosaic Muse head crowned with illuminated glass pigment
 * hoppers and turquoise ceramic nozzles rains ceramic pixel tiles onto a heavy
 * iron mosaic press bed with an oscillating geared brass flattening roller,
 * live `ArtifactKind === "image"` mosaic quantization, and an outbound rail sled.
 */
export function buildW06ImagePrint(
  kit: GlbKit,
  site: WorkshopSite,
  detail: 0 | 1 | 2,
): WorkshopModule {
  const group = new Group();
  group.name = "workshop_w06";
  group.position.set(site.x, site.y, site.z);
  group.rotation.y = site.yaw;

  const localGeoms: BufferGeometry[] = [];
  const localMats: Material[] = [];
  const localTextures: Texture[] = [];
  const localInstanced: InstancedMesh[] = [];
  const pickables: Object3D[] = [];
  let disposed = false;

  const trackGeom = <T extends BufferGeometry>(g: T): T => { localGeoms.push(g); return g; };
  const trackMat = <T extends Material>(m: T): T => { localMats.push(m); return m; };
  const addBox = (
    parent: Object3D, w: number, h: number, d: number, x: number, y: number, z: number, mat: Material,
  ): Mesh => {
    const m = new Mesh(trackGeom(new BoxGeometry(w, h, d)), mat);
    m.position.set(x, y, z);
    parent.add(m);
    return m;
  };

  const ironMat = trackMat(new MeshStandardMaterial({ color: "#1d2128", metalness: 0.8, roughness: 0.56 }));
  const steelMat = trackMat(new MeshStandardMaterial({ color: "#4e5560", metalness: 0.88, roughness: 0.3 }));
  const brassMat = trackMat(new MeshStandardMaterial({ color: "#b6853a", metalness: 0.86, roughness: 0.34 }));
  const brightBrassMat = trackMat(new MeshStandardMaterial({ color: "#d4a44e", metalness: 0.9, roughness: 0.24 }));
  const bronzeMat = trackMat(new MeshStandardMaterial({ color: "#785428", metalness: 0.84, roughness: 0.44 }));
  const ceramicTileMat = trackMat(new MeshStandardMaterial({ color: "#ffffff", metalness: 0.06, roughness: 0.24 }));

  // 1. Brass perimeter coping strips flush atop catwalks.ts riveted deck (zero coplanar slab)
  for (const sz of [-6.92, 6.92]) addBox(group, 15.0, 0.08, 0.16, 0, 0.04, sz, brassMat);

  // 2. Heavy iron mosaic grid bed & press (`w06_mosaic_press`) at local (0.6, 0.2, 0.4)
  const pressRoot = new Group();
  pressRoot.name = "w06_mosaic_press_root";
  pressRoot.position.set(PRESS_X, 0, PRESS_Z);
  pressRoot.userData = { workshopId: "w06" };
  addBox(pressRoot, 5.65, PRESS_Y, 4.35, 0, PRESS_Y * 0.5, 0, ironMat);

  const pressModel = kit.clone("w06_mosaic_press");
  pressModel.position.set(0, PRESS_Y, 0);
  pressRoot.add(pressModel);

  // Dynamic 512x512 glazed ceramic CanvasTexture mosaic plate (+0.041 m clearance above bed grid)
  let mosaicCanvas: HTMLCanvasElement | null = null;
  let mosaicTex: CanvasTexture | null = null;
  if (typeof document !== "undefined") {
    mosaicCanvas = document.createElement("canvas");
    mosaicCanvas.width = 512;
    mosaicCanvas.height = 512;
    paintDefaultLandscapeMosaic(mosaicCanvas);
    mosaicTex = new CanvasTexture(mosaicCanvas);
    mosaicTex.colorSpace = SRGBColorSpace;
    mosaicTex.needsUpdate = true;
    localTextures.push(mosaicTex);
  }
  const mosaicMat = trackMat(new MeshStandardMaterial({
    color: mosaicTex ? "#ffffff" : "#d89842",
    map: mosaicTex,
    emissive: new Color(mosaicTex ? "#ffffff" : "#d88a32"),
    emissiveMap: mosaicTex,
    emissiveIntensity: 0.35,
    roughness: 0.35,
    metalness: 0.05,
  }));
  const bedArtMesh = new Mesh(trackGeom(new PlaneGeometry(3.1, 3.04)), mosaicMat);
  bedArtMesh.rotation.x = -Math.PI * 0.5;
  bedArtMesh.position.set(-0.82, PRESS_Y + BED_ART_Y, 0);
  pressRoot.add(bedArtMesh);

  const { carriage: rollerCarriage, drum: rollerDrum } = buildAnimatedRollerCarriage(
    brassMat, brightBrassMat, ironMat, steelMat, localGeoms,
  );
  rollerCarriage.position.set(ROLLER_BASE_X, PRESS_Y, 0);
  pressRoot.add(rollerCarriage);
  group.add(pressRoot);
  pickables.push(pressRoot);

  // 3. Monumental Porcelain-Mosaic Muse Dispenser Head (`w06_muse_head`) suspended from rear cantilever
  const museRig = new Group();
  museRig.name = "w06_muse_head_root";
  museRig.userData = { workshopId: "w06" };

  // Rear cantilevered bronze crane boom reaching cleanly from rear gantry (z = -4.35) to Muse crown
  const boomZLen = Math.abs(MUSE_Z - REAR_GANTRY_Z) - 0.35;
  const boomZMid = (REAR_GANTRY_Z + (MUSE_Z - 0.35)) * 0.5;
  const boomReach = new Mesh(trackGeom(new CylinderGeometry(0.11, 0.13, boomZLen, 12)), bronzeMat);
  boomReach.rotation.x = Math.PI * 0.5;
  boomReach.position.set(MUSE_X - 0.2, 5.78, boomZMid);
  const boomDrop = new Mesh(trackGeom(new CylinderGeometry(0.11, 0.13, 1.38, 12)), ironMat);
  boomDrop.position.set(MUSE_X - 0.2, 5.14, MUSE_Z - 0.42);
  museRig.add(boomReach, boomDrop);

  const museHead = kit.clone("w06_muse_head");
  museHead.position.set(MUSE_X, MUSE_BASE_Y, MUSE_Z);
  museHead.rotation.set(0.16, MUSE_YAW, 0);

  const hopperGlowMats: MeshStandardMaterial[] = [];
  const hopperEmissiveHex: Record<string, string> = {
    crimson_tile: "#d8341c", amber_glow: "#e89820", ivory: "#e8dec6", cobalt: "#2660dc", turquoise: "#20bfb4",
  };
  museHead.traverse((node) => {
    if (!(node instanceof Mesh)) return;
    for (const [key, hex] of Object.entries(hopperEmissiveHex)) {
      if (node.name.includes(key) && node.material instanceof MeshStandardMaterial) {
        const cloned = node.material.clone();
        cloned.emissive = new Color(hex);
        cloned.emissiveIntensity = 0.52;
        node.material = cloned;
        localMats.push(cloned);
        hopperGlowMats.push(cloned);
        break;
      }
    }
  });
  museRig.add(museHead);
  group.add(museRig);
  pickables.push(museRig);

  // 4. Local deterministic falling ceramic pixel tile stream directly beneath the Muse nozzles
  const localTileCount = detail === 0 ? 10 : 18;
  const localTiles = new InstancedMesh(trackGeom(new BoxGeometry(0.11, 0.048, 0.11)), ceramicTileMat, localTileCount);
  localTiles.name = "w06_nozzle_tile_stream";
  const tmpCol = new Color();
  for (let i = 0; i < localTileCount; i += 1) {
    tmpCol.setHex(TILE_COLORS[i % TILE_COLORS.length]);
    localTiles.setColorAt(i, tmpCol);
  }
  if (localTiles.instanceColor) localTiles.instanceColor.needsUpdate = true;
  localInstanced.push(localTiles);
  group.add(localTiles);

  // 5. Outbound Rail Track + `rail_sled` carrying finished `w06_mosaic_plate` toward viaduct (+X)
  for (const rz of [-0.8, 0.8]) addBox(group, 4.4, 0.12, 0.1, 5.45, 0.06, rz, steelMat);
  const outboundSled = new Group();
  outboundSled.name = "w06_outbound_sled";
  outboundSled.position.set(5.1, 0.12, 0);
  outboundSled.userData = { workshopId: "w06" };
  outboundSled.add(kit.clone("rail_sled"));

  const finishedPlate = kit.clone("w06_mosaic_plate");
  finishedPlate.position.set(0, 0.85, 0);
  const sledArtMesh = new Mesh(trackGeom(new PlaneGeometry(1.96, 1.38)), mosaicMat);
  sledArtMesh.rotation.x = -Math.PI * 0.5;
  sledArtMesh.position.set(0, 0.85 + 0.265, 0);
  outboundSled.add(finishedPlate, sledArtMesh);
  group.add(outboundSled);
  pickables.push(outboundSled);

  // 6. Rear Overhead Gantry Beam, Slim Dark Flanged Stanchions (z < -3.0) & Beam-Mounted Insulators
  const topGantry = kit.clone("gantry_beam");
  topGantry.position.set(1.8, 5.72, REAR_GANTRY_Z);
  topGantry.scale.set(1.16, 0.72, 0.86);
  group.add(topGantry);

  buildFlangedStanchions(
    [[1.0, REAR_GANTRY_Z], [5.0, REAR_GANTRY_Z]],
    5.82,
    ironMat,
    brassMat,
    localGeoms,
    localInstanced,
    group,
  );

  const qId = new Quaternion();
  const sIns = new Vector3(0.9, 0.9, 0.9);
  const insPts: readonly [number, number, number][] = [
    [-1.4, 7.22, REAR_GANTRY_Z],
    [1.0, 7.22, REAR_GANTRY_Z],
    [3.1, 7.22, REAR_GANTRY_Z],
    [5.0, 7.22, REAR_GANTRY_Z],
  ];
  const stampedInsulators = kit.stampInstanced(
    "insulator_turquoise",
    insPts.map(([ix, iy, iz]) => new Matrix4().compose(new Vector3(ix, iy, iz), qId, sIns)),
    group,
    "w06_insulators",
  );

  let loadedImageUrl: string | null = null;
  let loadSeq = 0;
  const tmpM4 = new Matrix4();
  const tmpPos = new Vector3();
  const tmpQuat = new Quaternion();
  const tmpScale = new Vector3();
  const yAxis = new Vector3(0.3, 1, 0.2).normalize();
  const cosMuse = Math.cos(MUSE_YAW);
  const sinMuse = Math.sin(MUSE_YAW);

  const updateTileStream = (t: number, act: number): void => {
    const dropStart = MUSE_BASE_Y + 0.34;
    const dropHeight = dropStart - (PRESS_Y + BED_ART_Y + 0.03);
    const speed = 0.72 + act * 0.55;
    for (let i = 0; i < localTileCount; i += 1) {
      const uNoz = ((i % 10) / 9) * 2 - 1;
      const rawPhase = t * speed + hash01(i * 11.7);
      const age = rawPhase - Math.floor(rawPhase);
      const nx = uNoz * 0.88 + (hash01(i * 3.9) - 0.5) * 0.1;
      const nz = 0.42 - uNoz * uNoz * 0.3 + (hash01(i * 5.3) - 0.5) * 0.1;
      const sc = Math.min(1, age * 6) * (1 - Math.max(0, (age - 0.88) / 0.12));

      tmpPos.set(MUSE_X + nx * cosMuse + nz * sinMuse, dropStart - age * age * dropHeight, MUSE_Z - nx * sinMuse + nz * cosMuse);
      tmpQuat.setFromAxisAngle(yAxis, age * 5.2 + i * 0.7);
      tmpScale.setScalar(Math.max(0.001, sc));
      tmpM4.compose(tmpPos, tmpQuat, tmpScale);
      localTiles.setMatrixAt(i, tmpM4);
    }
    localTiles.instanceMatrix.needsUpdate = true;
  };
  updateTileStream(STILL_TIME, 0.55);

  return {
    id: "w06",
    group,
    lampSpots: [
      siteToWorld(site, -1.0, 5.2, 1.4),
      siteToWorld(site, 2.2, 4.1, 1.8),
    ],
    pickables,
    tileOrigin: siteToWorld(site, -0.85, PRESS_Y + BED_ART_Y + 0.25, -0.25),

    bindOrders(orders: readonly FactoryOrder[], routings: readonly OrderWorkshopRouting[], _say: Say): void {
      const sessionId = orders[0]?.session_id ?? null;
      for (const p of pickables) p.userData.orderSessionId = sessionId;

      const imageUrl = routings.find((r) => r.imageArtifactUrl !== null)?.imageArtifactUrl ?? null;
      if (imageUrl === loadedImageUrl || !mosaicCanvas || !mosaicTex) return;
      loadedImageUrl = imageUrl;
      loadSeq += 1;
      const seq = loadSeq;

      if (!imageUrl) {
        paintDefaultLandscapeMosaic(mosaicCanvas);
        mosaicTex.needsUpdate = true;
        return;
      }
      if (typeof Image === "undefined") return;
      const img = new Image();
      img.crossOrigin = "anonymous";
      img.onload = () => {
        if (disposed || seq !== loadSeq || !mosaicCanvas || !mosaicTex) return;
        if (quantizeImageToMosaic(mosaicCanvas, img, imageUrl)) {
          mosaicTex.needsUpdate = true;
        }
      };
      img.onerror = () => {
        if (disposed || seq !== loadSeq || !mosaicCanvas || !mosaicTex) return;
        paintDefaultLandscapeMosaic(mosaicCanvas);
        mosaicTex.needsUpdate = true;
      };
      img.src = imageUrl;
    },

    update(ctx: WorkshopUpdateContext): void {
      const t = ctx.still ? STILL_TIME : ctx.time;
      const act = ctx.still ? 0.55 : Math.max(0.2, ctx.activity);

      const rollerX = ROLLER_BASE_X + Math.sin(t * (0.62 + act * 0.45)) * 0.22;
      rollerCarriage.position.x = rollerX;
      rollerDrum.rotation.z = -(rollerX - ROLLER_BASE_X) / 0.32;

      for (let i = 0; i < hopperGlowMats.length; i += 1) {
        const pulse = 0.65 + 0.35 * Math.sin(t * 1.8 + i * 1.15);
        hopperGlowMats[i].emissiveIntensity = 0.36 + pulse * (0.24 + act * 0.16);
      }

      updateTileStream(t, act);

      const sledU = ctx.still ? 0.35 : 0.5 - 0.5 * Math.cos(t * (0.24 + act * 0.2));
      outboundSled.position.x = 4.85 + sledU * 1.15;
    },

    dispose(): void {
      disposed = true;
      for (const inst of stampedInsulators) inst.removeFromParent();
      for (const inst of localInstanced) inst.dispose();
      for (const g of localGeoms) g.dispose();
      for (const m of localMats) m.dispose();
      for (const tex of localTextures) tex.dispose();
    },
  };
}
