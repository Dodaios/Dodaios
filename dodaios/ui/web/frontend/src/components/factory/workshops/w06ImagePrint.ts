import {
  BoxGeometry, BufferAttribute, CanvasTexture, Color, CylinderGeometry, DataTexture, Group,
  InstancedMesh, Matrix4, Mesh, MeshStandardMaterial, Object3D, PlaneGeometry, PointLight,
  Quaternion, SRGBColorSpace, TorusGeometry, Vector3,
  type BufferGeometry, type Material, type Texture,
} from "three";

import type { FactoryOrder } from "../data/orders";
import type { OrderWorkshopRouting } from "../data/workshopRouter";
import type { Say } from "../line/plateArt";
import { applyIndustrialSurfaceShader } from "../shaders/industrialPbrPatch";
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
const GRID_COLS = 72;
const GRID_ROWS = 48;
const MOSAIC_W = 1152; // 72 * 16 px per glazed ceramic tessera
const MOSAIC_H = 768;  // 48 * 16 px per glazed ceramic tessera
const TILE_COLORS: readonly number[] = [0xd63624, 0xf29a1e, 0xece3cf, 0x245ad6, 0x22b8ad];
const SCATTER_TILE_RGB: readonly (readonly [number, number, number])[] = [
  [216, 48, 32],   // Crimson smalti
  [244, 152, 26],  // Amber gold
  [30, 188, 178],  // Glazed turquoise
  [34, 92, 214],   // Deep cobalt
  [226, 212, 184], // Antique ivory
];

interface PineSpire {
  readonly u: number;
  readonly baseV: number;
  readonly height: number;
  readonly halfWidth: number;
}

const SHORELINE_PINES: readonly PineSpire[] = [
  { u: 0.045, baseV: 0.77, height: 0.22, halfWidth: 0.030 },
  { u: 0.090, baseV: 0.75, height: 0.19, halfWidth: 0.026 },
  { u: 0.135, baseV: 0.72, height: 0.17, halfWidth: 0.024 },
  { u: 0.178, baseV: 0.70, height: 0.14, halfWidth: 0.021 },
  { u: 0.222, baseV: 0.67, height: 0.11, halfWidth: 0.019 },
  { u: 0.265, baseV: 0.66, height: 0.09, halfWidth: 0.017 },
  { u: 0.305, baseV: 0.65, height: 0.075, halfWidth: 0.015 },
  { u: 0.685, baseV: 0.59, height: 0.068, halfWidth: 0.013 },
  { u: 0.728, baseV: 0.585, height: 0.082, halfWidth: 0.014 },
  { u: 0.772, baseV: 0.58, height: 0.076, halfWidth: 0.014 },
  { u: 0.818, baseV: 0.575, height: 0.088, halfWidth: 0.015 },
  { u: 0.862, baseV: 0.575, height: 0.078, halfWidth: 0.014 },
  { u: 0.908, baseV: 0.58, height: 0.086, halfWidth: 0.015 },
  { u: 0.952, baseV: 0.585, height: 0.074, halfWidth: 0.014 },
];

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
  const pad = Math.max(1.15, w * 0.095);
  const tx = x + pad;
  const ty = y + pad;
  const tw = Math.max(1, w - pad * 2);
  const th = Math.max(1, h - pad * 2);
  const d = (jitter - 0.5) * 26;

  // Fired ceramic glaze core
  ctx.fillStyle = `rgb(${clampByte(r + d)},${clampByte(g + d * 0.86)},${clampByte(b + d * 0.72)})`;
  ctx.fillRect(tx, ty, tw, th);

  // Subtle kiln-glazed top & left highlight bevel
  const bevelH = Math.max(1.2, th * 0.19);
  const bevelW = Math.max(1.0, tw * 0.14);
  ctx.fillStyle = `rgba(255,250,232,${(0.22 + jitter * 0.14).toFixed(3)})`;
  ctx.fillRect(tx, ty, tw, bevelH);
  ctx.fillStyle = `rgba(255,246,220,${(0.11 + jitter * 0.08).toFixed(3)})`;
  ctx.fillRect(tx, ty, bevelW, th);

  // Glazed ceramic corner specular sparkle
  if (jitter > 0.58) {
    ctx.fillStyle = `rgba(255,254,242,${(0.22 + (jitter - 0.58) * 0.5).toFixed(3)})`;
    ctx.fillRect(tx + 0.6, ty + 0.6, Math.max(1.5, tw * 0.28), Math.max(1.2, th * 0.22));
  }

  // Deep bottom & right shadow bevel framing the dark hairline grout
  ctx.fillStyle = "rgba(8,6,4,0.36)";
  ctx.fillRect(tx, ty + th - bevelH, tw, bevelH);
  ctx.fillStyle = "rgba(8,6,4,0.24)";
  ctx.fillRect(tx + tw - bevelW, ty, bevelW, th);
}

/** Draws an authentic dark recessed empty cast-iron waffle-grid pocket awaiting ceramic tiles. */
function drawEmptyWaffleSocket(
  ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, jit: number,
): void {
  const rim = Math.max(1.3, w * 0.11);
  // Dark iron waffle-grid ridge
  const ridge = clampByte(44 + jit * 12);
  ctx.fillStyle = `rgb(${ridge + 6},${ridge + 2},${ridge - 2})`;
  ctx.fillRect(x, y, w, h);
  // Subtle metallic bevel on bottom/right waffle rim
  ctx.fillStyle = "rgba(116,96,72,0.28)";
  ctx.fillRect(x + w - rim * 0.85, y, rim * 0.85, h);
  ctx.fillRect(x, y + h - rim * 0.85, w, rim * 0.85);
  // Deep recessed soot-iron cavity
  ctx.fillStyle = `rgb(${clampByte(17 + jit * 6)},${clampByte(14 + jit * 5)},${clampByte(12 + jit * 4)})`;
  ctx.fillRect(x + rim, y + rim, Math.max(1, w - rim * 2), Math.max(1, h - rim * 2));
  // Recessed inner top-left cast shadow
  ctx.fillStyle = "rgba(4,3,2,0.72)";
  ctx.fillRect(x + rim, y + rim, Math.max(1, w - rim * 2), Math.max(1.4, (h - rim * 2) * 0.28));
  ctx.fillRect(x + rim, y + rim, Math.max(1.4, (w - rim * 2) * 0.25), Math.max(1, h - rim * 2));
}

function evalMountainProfile(u: number): { ridgeV: number; slopeGrad: number } {
  const peak = (center: number, height: number, width: number): number => {
    const dx = Math.abs(u - center) / width;
    return height * Math.max(0, 1 - dx * 0.82) * Math.exp(-dx * dx * 0.55);
  };
  const evalAt = (x: number): number => {
    const pLeftFar = peak(0.08, 0.14, 0.14);
    const pLeftHero = peak(0.24, 0.255, 0.17);
    const pLeftShoulder = peak(0.36, 0.12, 0.12);
    const pMidDistant = peak(0.54, 0.085, 0.13);
    const pRightHero = peak(0.74, 0.245, 0.16);
    const pRightFar = peak(0.89, 0.19, 0.15);
    const jagged = 0.011 * Math.sin(x * 54.0 + 0.4) + 0.006 * Math.cos(x * 112.0);
    return 0.47 - Math.max(pLeftFar, pLeftHero, pLeftShoulder, pMidDistant, pRightHero, pRightFar) + jagged;
  };
  const ridgeV = evalAt(u);
  const slopeGrad = (evalAt(u + 0.012) - evalAt(u - 0.012)) / 0.024;
  return { ridgeV, slopeGrad };
}

function inShorelinePine(u: number, v: number): number {
  for (let i = 0; i < SHORELINE_PINES.length; i += 1) {
    const p = SHORELINE_PINES[i];
    if (v > p.baseV || v < p.baseV - p.height) continue;
    const t = (v - (p.baseV - p.height)) / p.height; // 0 at apex, 1 at base
    const tierWave = 0.84 + 0.22 * Math.sin(t * 22.0 + i * 1.3);
    if (Math.abs(u - p.u) < p.halfWidth * (0.14 + 0.86 * t) * tierWave) {
      return 1 - t;
    }
  }
  return -1;
}

/**
 * Paints the museum-grade 72x48 glazed ceramic sunset-mountain-and-lake mosaic
 * matching `06-Bilddruckerei.png`, including the authentic bottom-right dark
 * recessed empty iron waffle-grid wedge with scattered waiting ceramic tiles.
 */
function paintDefaultLandscapeMosaic(canvas: HTMLCanvasElement, showUnfinishedWedge: boolean): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const cw = canvas.width;
  const ch = canvas.height;
  const cellW = cw / GRID_COLS;
  const cellH = ch / GRID_ROWS;
  ctx.fillStyle = "#120d09";
  ctx.fillRect(0, 0, cw, ch);

  const sunU = 0.535;
  const sunV = 0.255;

  for (let row = 0; row < GRID_ROWS; row += 1) {
    const v = (row + 0.5) / GRID_ROWS;
    for (let col = 0; col < GRID_COLS; col += 1) {
      const u = (col + 0.5) / GRID_COLS;
      const jit = hash01(row * 73.13 + col * 31.71 + 7.1);
      const cellX = col * cellW;
      const cellY = row * cellH;

      // Bottom-right dark recessed empty iron waffle-grid wedge + scattered waiting tiles
      if (showUnfinishedWedge) {
        const stairNoise = (hash01(row * 17.3 + col * 9.7) - 0.5) * 0.08;
        const wedgeVal = (u - 0.62) * 1.18 + (v - 0.52) * 1.08 + stairNoise;
        if (wedgeVal > 0.44) {
          const scatterChance = wedgeVal < 0.62 ? 0.34 : 0.13;
          if (hash01(row * 113.7 + col * 59.3) < scatterChance) {
            const tileIdx = Math.floor(hash01(row * 29.1 + col * 43.7) * SCATTER_TILE_RGB.length);
            const [sr, sg, sb] = SCATTER_TILE_RGB[tileIdx];
            drawGlazedTessera(ctx, cellX, cellY, cellW, cellH, sr, sg, sb, jit);
          } else {
            drawEmptyWaffleSocket(ctx, cellX, cellY, cellW, cellH, jit);
          }
          continue;
        }
      }

      const { ridgeV, slopeGrad } = evalMountainProfile(u);
      const hillBackV = 0.495 + 0.032 * Math.sin(u * 8.4 + 0.9) - 0.025 * Math.exp(-Math.pow((u - 0.22) / 0.18, 2));
      const hillFrontV = 0.555 + 0.026 * Math.cos(u * 10.5 - 0.5) - 0.032 * Math.exp(-Math.pow((u - 0.72) / 0.22, 2));
      const lakeTopV = 0.615 + 0.018 * Math.sin(u * 6.5 + 0.2);
      const foreBankV = 0.875 - 0.125 * Math.exp(-Math.pow((u - 0.14) / 0.24, 2)) + 0.015 * Math.sin(u * 26.0);

      const sunDist = Math.hypot((u - sunU) * 1.24, v - sunV);
      const pineApex = inShorelinePine(u, v);

      let r = 204;
      let g = 62;
      let b = 18;

      if (v < ridgeV) {
        // Blazing golden-orange rising sun & radiant crimson-amber Venetian mosaic sky
        if (sunDist < 0.195) {
          const core = 1.0 - sunDist / 0.195;
          const ring = 0.5 + 0.5 * Math.sin(sunDist * 42.0);
          r = 255;
          g = 152 + core * 84 + ring * 12;
          b = 18 + core * 54;
        } else {
          const radialGlow = Math.max(0, 1.0 - sunDist * 1.48);
          const horizonWarm = Math.max(0, 1.0 - Math.abs(v - ridgeV) * 3.2);
          const warmth = Math.min(1, radialGlow * 0.82 + horizonWarm * 0.36);
          r = 148 + warmth * 104 + (jit > 0.86 ? 26 : 0);
          g = 28 + warmth * 108 + (jit > 0.86 ? 22 : 0);
          b = 14 + warmth * 24;
        }
      } else if (pineApex >= 0 && v >= hillBackV - 0.06) {
        // Dark evergreen pine tree silhouettes along left & right shorelines
        const sunTip = pineApex > 0.65 && jit > 0.55;
        r = sunTip ? 44 : 11 + jit * 12;
        g = sunTip ? 92 : 42 + jit * 26;
        b = sunTip ? 40 : 28 + jit * 18;
      } else if (v < hillBackV) {
        // Dramatic jagged snow-capped cobalt-blue mountain range
        const depthBelowRidge = v - ridgeV;
        const facesSun = (u < sunU && slopeGrad > -0.15) || (u >= sunU && slopeGrad < 0.15);
        const snowBand = (facesSun ? 0.088 : 0.044) + 0.018 * Math.sin(u * 48.0 + row * 0.65);
        const snowStreak = depthBelowRidge < snowBand && (facesSun || jit > 0.36);
        if (snowStreak) {
          if (facesSun) { r = 244; g = 238; b = 224; }
          else { r = 158; g = 186; b = 228; }
        } else {
          const facet = 0.5 + 0.5 * Math.sin(u * 30.0 + v * 16.0 * (facesSun ? 1 : -1));
          const sunlit = facesSun ? 0.25 : -0.16;
          r = 16 + facet * 32 + sunlit * 28;
          g = 54 + facet * 64 + sunlit * 40;
          b = 154 + facet * 82 + sunlit * 36;
        }
      } else if (v < lakeTopV) {
        // Layered turquoise-teal foothills descending to the lake
        if (v < hillFrontV) {
          const shade = 0.5 + 0.5 * Math.sin(u * 14.0 + v * 12.0);
          r = 18 + shade * 20;
          g = 112 + shade * 42;
          b = 140 + shade * 38;
        } else {
          const sunAxis = Math.exp(-Math.pow((u - sunU) / 0.36, 2));
          r = 22 + sunAxis * 34 + jit * 16;
          g = 154 + sunAxis * 42 + jit * 32;
          b = 148 + jit * 28;
        }
      } else if (v < foreBankV) {
        // Deep cobalt lake water with shimmering golden-orange sun reflection path
        const lakeDepth = (v - lakeTopV) / Math.max(0.05, foreBankV - lakeTopV);
        const spread = 0.06 + lakeDepth * 0.19;
        const distAxis = Math.abs(u - sunU) / spread;
        const ripple = 0.52 + 0.48 * Math.sin(row * 2.45 + Math.sin(col * 0.55) * 1.4);
        const refl = Math.exp(-distAxis * distAxis * 1.15) * ripple;
        if (refl > 0.34) {
          const hot = Math.min(1, (refl - 0.34) / 0.52);
          r = 248;
          g = 118 + hot * 114;
          b = 22 + hot * 48;
        } else if (refl > 0.18 && jit > 0.42) {
          r = 220; g = 104; b = 34;
        } else {
          const waterBand = 0.5 + 0.5 * Math.sin(row * 1.9 + u * 18.0);
          r = 14 + waterBand * 16;
          g = 58 + waterBand * 44 + (1 - lakeDepth) * 24;
          b = 156 + waterBand * 62;
        }
      } else {
        // Foreground left mossy-rocky shoreline bank
        const rockSel = hash01(row * 23.7 + col * 13.9);
        if (rockSel < 0.38) { r = 42; g = 132; b = 88; }
        else if (rockSel < 0.68) { r = 178; g = 122; b = 52; }
        else if (rockSel < 0.86) { r = 38; g = 88; b = 152; }
        else { r = 158; g = 78; b = 46; }
      }

      drawGlazedTessera(ctx, cellX, cellY, cellW, cellH, r, g, b, jit);
    }
  }
}

/** Quantizes a real loaded `ArtifactKind === "image"` into crisp 72x48 glazed ceramic tesserae. */
function quantizeImageToMosaic(canvas: HTMLCanvasElement, img: HTMLImageElement, srcUrl: string): boolean {
  const ctx = canvas.getContext("2d");
  if (!ctx || typeof document === "undefined") return false;
  const sample = document.createElement("canvas");
  sample.width = GRID_COLS;
  sample.height = GRID_ROWS;
  const sCtx = sample.getContext("2d");
  if (!sCtx) return false;

  const isSvg = srcUrl.startsWith("data:image/svg") || /\.svg(?:$|\?)/i.test(srcUrl);
  const iw = img.naturalWidth || img.width;
  const ih = img.naturalHeight || img.height;

  // Use 5-arg drawImage for SVGs (Chromium 9-arg source-rect cropping fails on viewBox-only SVGs)
  if (isSvg || iw <= 0 || ih <= 0) {
    sCtx.drawImage(img, 0, 0, GRID_COLS, GRID_ROWS);
  } else {
    const targetAspect = GRID_COLS / GRID_ROWS;
    const srcAspect = iw / ih;
    const cropW = srcAspect > targetAspect ? ih * targetAspect : iw;
    const cropH = srcAspect > targetAspect ? ih : iw / targetAspect;
    sCtx.drawImage(img, (iw - cropW) * 0.5, (ih - cropH) * 0.5, cropW, cropH, 0, 0, GRID_COLS, GRID_ROWS);
  }

  let pixels: Uint8ClampedArray;
  try {
    pixels = sCtx.getImageData(0, 0, GRID_COLS, GRID_ROWS).data;
  } catch {
    return false;
  }

  // Reject blank/transparent rasterizations so the vibrant default sunset mosaic is never wiped black
  const totalPixels = GRID_COLS * GRID_ROWS;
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

  const cellW = canvas.width / GRID_COLS;
  const cellH = canvas.height / GRID_ROWS;
  ctx.fillStyle = "#120d09";
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  for (let row = 0; row < GRID_ROWS; row += 1) {
    for (let col = 0; col < GRID_COLS; col += 1) {
      const idx = (row * GRID_COLS + col) * 4;
      const r = pixels[idx];
      const g = pixels[idx + 1];
      const b = pixels[idx + 2];
      const avg = (r + g + b) / 3;
      const jit = hash01(row * 31.1 + col * 17.3);
      drawGlazedTessera(
        ctx, col * cellW, row * cellH, cellW, cellH,
        avg + (r - avg) * 1.24, avg + (g - avg) * 1.24, avg + (b - avg) * 1.24, jit,
      );
    }
  }
  return true;
}

/**
 * Extracts porcelain mosaic face triangles from `w06_muse_head` (whether merged
 * into `M_FactoryPbrPalette` or standalone) and assigns warm antique ivory
 * (`#d9cdb6`, `roughness: 0.34`) so classical facial planes show chiaroscuro depth.
 */
function applyAntiqueIvoryMusePorcelain(
  museHead: Object3D,
  ivoryMat: MeshStandardMaterial,
  localGeoms: BufferGeometry[],
): void {
  const toSplit: Mesh[] = [];
  museHead.traverse((node) => {
    if (!(node instanceof Mesh) || !(node.material instanceof MeshStandardMaterial)) return;
    if (node.name === "MusePorcelainMosaic" || node.material.name === "M_PorcelainIvory") {
      node.material = ivoryMat;
      return;
    }
    if (node.material.name === "M_FactoryPbrPalette" && node.material.map instanceof DataTexture) {
      toSplit.push(node);
    }
  });

  for (const mesh of toSplit) {
    const mat = mesh.material as MeshStandardMaterial;
    const colorMap = mat.map as DataTexture;
    const mrMap = mat.metalnessMap instanceof DataTexture ? mat.metalnessMap : null;
    const colorImg = colorMap.image as { data?: Uint8Array; width?: number } | undefined;
    const mrImg = mrMap?.image as { data?: Uint8Array } | undefined;
    const colorData = colorImg?.data;
    const width = colorImg?.width ?? 0;
    const pos = mesh.geometry.getAttribute("position") as BufferAttribute | undefined;
    const norm = mesh.geometry.getAttribute("normal") as BufferAttribute | undefined;
    const uv = mesh.geometry.getAttribute("uv") as BufferAttribute | undefined;
    const colAttr = mesh.geometry.getAttribute("color") as BufferAttribute | undefined;
    if (!colorData || width <= 0 || !pos || !uv) continue;

    const index = mesh.geometry.getIndex();
    const triCount = index ? Math.floor(index.count / 3) : Math.floor(pos.count / 3);
    const ivoryTris: number[] = [];
    const restTris: number[] = [];

    for (let t = 0; t < triCount; t += 1) {
      const i0 = index ? index.getX(t * 3) : t * 3;
      const i1 = index ? index.getX(t * 3 + 1) : t * 3 + 1;
      const i2 = index ? index.getX(t * 3 + 2) : t * 3 + 2;
      const slot = Math.max(0, Math.min(width - 1, Math.floor(uv.getX(i0) * width)));
      const off = slot * 4;
      const r = colorData[off];
      const g = colorData[off + 1];
      const b = colorData[off + 2];
      const metal = mrImg?.data ? mrImg.data[off + 2] : 0;
      const cy = (pos.getY(i0) + pos.getY(i1) + pos.getY(i2)) / 3;
      if (r > 185 && g > 175 && b > 150 && metal < 48 && cy > 0.95 && cy < 2.65) {
        ivoryTris.push(i0, i1, i2);
      } else {
        restTris.push(i0, i1, i2);
      }
    }
    if (ivoryTris.length === 0) continue;

    const buildSubset = (indices: readonly number[]): BufferGeometry => {
      const n = indices.length;
      const pOut = new Float32Array(n * 3);
      const nOut = norm ? new Float32Array(n * 3) : null;
      const uOut = new Float32Array(n * 2);
      const cOut = new Float32Array(n * 3);
      for (let i = 0; i < n; i += 1) {
        const idx = indices[i];
        pOut[i * 3] = pos.getX(idx);
        pOut[i * 3 + 1] = pos.getY(idx);
        pOut[i * 3 + 2] = pos.getZ(idx);
        if (nOut && norm) {
          nOut[i * 3] = norm.getX(idx);
          nOut[i * 3 + 1] = norm.getY(idx);
          nOut[i * 3 + 2] = norm.getZ(idx);
        }
        uOut[i * 2] = uv.getX(idx);
        uOut[i * 2 + 1] = uv.getY(idx);
        if (colAttr) {
          cOut[i * 3] = colAttr.getX(idx);
          cOut[i * 3 + 1] = colAttr.getY(idx);
          cOut[i * 3 + 2] = colAttr.getZ(idx);
        } else {
          cOut[i * 3] = cOut[i * 3 + 1] = cOut[i * 3 + 2] = 1;
        }
      }
      const gOut = mesh.geometry.clone();
      gOut.setIndex(null);
      gOut.setAttribute("position", new BufferAttribute(pOut, 3));
      if (nOut) gOut.setAttribute("normal", new BufferAttribute(nOut, 3));
      else gOut.computeVertexNormals();
      gOut.setAttribute("uv", new BufferAttribute(uOut, 2));
      gOut.setAttribute("color", new BufferAttribute(cOut, 3));
      gOut.computeBoundingBox();
      gOut.computeBoundingSphere();
      localGeoms.push(gOut);
      return gOut;
    };

    const faceMesh = new Mesh(buildSubset(ivoryTris), ivoryMat);
    faceMesh.name = "MusePorcelainFace_AntiqueIvory";
    faceMesh.castShadow = mesh.castShadow;
    faceMesh.receiveShadow = mesh.receiveShadow;
    mesh.parent?.add(faceMesh);

    if (restTris.length > 0) {
      mesh.geometry = buildSubset(restTris);
    } else {
      mesh.visible = false;
    }
  }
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

  // Dynamic 1152x768 (72x48 glazed tesserae) mosaic bed + finished outbound plate textures
  const createMosaicTexture = (showWedge: boolean): { canvas: HTMLCanvasElement; tex: CanvasTexture } | null => {
    if (typeof document === "undefined") return null;
    const canvas = document.createElement("canvas");
    canvas.width = MOSAIC_W;
    canvas.height = MOSAIC_H;
    paintDefaultLandscapeMosaic(canvas, showWedge);
    const tex = new CanvasTexture(canvas);
    tex.colorSpace = SRGBColorSpace;
    tex.anisotropy = 8;
    tex.needsUpdate = true;
    localTextures.push(tex);
    return { canvas, tex };
  };
  const bedMosaic = createMosaicTexture(true);
  const plateMosaic = createMosaicTexture(false);

  const makeMosaicMat = (tex: CanvasTexture | null): MeshStandardMaterial => trackMat(new MeshStandardMaterial({
    color: tex ? "#ffffff" : "#d89842",
    map: tex,
    emissive: new Color(tex ? "#ffffff" : "#d88a32"),
    emissiveMap: tex,
    emissiveIntensity: 0.32,
    roughness: 0.30,
    metalness: 0.06,
  }));
  const bedMosaicMat = makeMosaicMat(bedMosaic?.tex ?? null);
  const plateMosaicMat = makeMosaicMat(plateMosaic?.tex ?? null);

  const bedArtMesh = new Mesh(trackGeom(new PlaneGeometry(3.12, 3.04)), bedMosaicMat);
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

  // Warm aged antique-bisque ivory porcelain with Blender-baked 48-ray AO + ceramic tile crevices
  const museIvoryMat = trackMat(
    applyIndustrialSurfaceShader(
      new MeshStandardMaterial({
        color: "#cfc3aa",
        vertexColors: true,
        roughness: 0.40,
        metalness: 0.04,
        envMapIntensity: 0.48,
      }),
      { grainStrength: 0.9, edgeWear: 1.2, normalBump: 0.85, abyssBounce: 0.35 },
    ),
  );
  applyAntiqueIvoryMusePorcelain(museHead, museIvoryMat, localGeoms);

  // Oblique far-left raking sculpt light carving classical chiaroscuro relief across eyelids, nose & cheeks
  const museSculptLight = new PointLight("#ffd49a", 3.2, 9.5, 2.0);
  museSculptLight.position.set(MUSE_X - 2.65, MUSE_BASE_Y + 2.55, MUSE_Z - 0.08);
  museRig.add(museSculptLight);

  const hopperGlowMats: { mat: MeshStandardMaterial; scale: number }[] = [];
  const hopperEmissiveHex: Record<string, { hex: string; scale: number }> = {
    crimson_tile: { hex: "#d8341c", scale: 1.0 },
    amber_glow: { hex: "#e89820", scale: 0.96 },
    ivory: { hex: "#d9cdb6", scale: 0.62 },
    cobalt: { hex: "#2660dc", scale: 1.05 },
    turquoise: { hex: "#20bfb4", scale: 1.0 },
  };
  museHead.traverse((node) => {
    if (!(node instanceof Mesh)) return;
    for (const [key, spec] of Object.entries(hopperEmissiveHex)) {
      if (node.name.includes(key) && node.material instanceof MeshStandardMaterial) {
        const cloned = node.material.clone();
        cloned.emissive = new Color(spec.hex);
        cloned.emissiveIntensity = 0.48 * spec.scale;
        node.material = cloned;
        localMats.push(cloned);
        hopperGlowMats.push({ mat: cloned, scale: spec.scale });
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
  const sledArtMesh = new Mesh(trackGeom(new PlaneGeometry(1.96, 1.38)), plateMosaicMat);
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
    // Kept clear of Muse's frontal porcelain plane so pooled tungsten lamps never bleach her face
    lampSpots: [
      siteToWorld(site, 3.6, 4.6, 2.5),
      siteToWorld(site, -5.2, 4.2, 3.4),
    ],
    pickables,
    tileOrigin: siteToWorld(site, -0.85, PRESS_Y + BED_ART_Y + 0.25, -0.25),

    bindOrders(orders: readonly FactoryOrder[], routings: readonly OrderWorkshopRouting[], _say: Say): void {
      const sessionId = orders[0]?.session_id ?? null;
      for (const p of pickables) p.userData.orderSessionId = sessionId;

      const imageUrl = routings.find((r) => r.imageArtifactUrl !== null)?.imageArtifactUrl ?? null;
      if (imageUrl === loadedImageUrl || !bedMosaic) return;
      loadedImageUrl = imageUrl;
      loadSeq += 1;
      const seq = loadSeq;

      const restoreDefault = (): void => {
        paintDefaultLandscapeMosaic(bedMosaic.canvas, true);
        bedMosaic.tex.needsUpdate = true;
        if (plateMosaic) {
          paintDefaultLandscapeMosaic(plateMosaic.canvas, false);
          plateMosaic.tex.needsUpdate = true;
        }
      };

      if (!imageUrl) {
        restoreDefault();
        return;
      }
      if (typeof Image === "undefined") return;
      const img = new Image();
      img.crossOrigin = "anonymous";
      img.onload = () => {
        if (disposed || seq !== loadSeq) return;
        if (quantizeImageToMosaic(bedMosaic.canvas, img, imageUrl)) {
          bedMosaic.tex.needsUpdate = true;
        }
        if (plateMosaic && quantizeImageToMosaic(plateMosaic.canvas, img, imageUrl)) {
          plateMosaic.tex.needsUpdate = true;
        }
      };
      img.onerror = () => {
        if (disposed || seq !== loadSeq) return;
        restoreDefault();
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
        const entry = hopperGlowMats[i];
        entry.mat.emissiveIntensity = (0.32 + pulse * (0.22 + act * 0.14)) * entry.scale;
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
