import {
  AdditiveBlending,
  CanvasTexture,
  Color,
  DoubleSide,
  LinearSRGBColorSpace,
  MeshBasicMaterial,
  MeshPhysicalMaterial,
  MeshStandardMaterial,
  RepeatWrapping,
  SRGBColorSpace,
  type Texture,
} from "three";

import { PALETTE } from "./contracts";

/**
 * Stylized High-Craft PBR material & procedural texture kit for the Agent
 * Factory 2.0 Campus.
 *
 * Every transparent or glowing material uses `depthWrite: false` and every
 * flush ground decal/conduit uses `polygonOffset` so zero Z-fighting occurs.
 */

export interface CampusMaterials {
  plazaTile: MeshStandardMaterial;
  deckConcrete: MeshStandardMaterial;
  foundryFloor: MeshStandardMaterial;
  darkSlate: MeshStandardMaterial;
  gunmetal: MeshStandardMaterial;
  ceramic: MeshStandardMaterial;
  ceramicAccent: MeshStandardMaterial;
  brass: MeshStandardMaterial;
  copper: MeshStandardMaterial;
  safetyYellow: MeshStandardMaterial;
  terracotta: MeshStandardMaterial;
  foliageLight: MeshStandardMaterial;
  foliageDark: MeshStandardMaterial;
  grass: MeshStandardMaterial;
  hillRock: MeshStandardMaterial;
  water: MeshPhysicalMaterial;
  glass: MeshPhysicalMaterial;
  glassWarm: MeshPhysicalMaterial;
  holoCyan: MeshBasicMaterial;
  holoAmber: MeshBasicMaterial;
  holoEmerald: MeshBasicMaterial;
  holoCrimson: MeshBasicMaterial;
  conduitCyan: MeshBasicMaterial;
  conduitAmber: MeshBasicMaterial;
  conduitEmerald: MeshBasicMaterial;
  conduitCrimson: MeshBasicMaterial;
  screenCode: MeshBasicMaterial;
  screenBlueprint: MeshBasicMaterial;
  lampWarm: MeshBasicMaterial;
  lampCyan: MeshBasicMaterial;
  lampEmerald: MeshBasicMaterial;
  lampCrimson: MeshBasicMaterial;
  dispose: () => void;
}

function makeCanvas(size: number): [HTMLCanvasElement, CanvasRenderingContext2D | null] {
  if (typeof document === "undefined" || (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent))) {
    return [null as unknown as HTMLCanvasElement, null];
  }
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  return [canvas, canvas.getContext("2d")];
}

function seeded(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0;
    return state / 4294967296;
  };
}

function makeTileTexture(
  textures: Texture[],
  size: number,
  base: string,
  grout: string,
  grid: number,
  seed: number,
  stripe = false,
): CanvasTexture | null {
  const [canvas, ctx] = makeCanvas(size);
  if (!ctx) return null;
  const rand = seeded(seed);
  ctx.fillStyle = base;
  ctx.fillRect(0, 0, size, size);

  const cell = size / grid;
  for (let gx = 0; gx < grid; gx += 1) {
    for (let gy = 0; gy < grid; gy += 1) {
      const shade = Math.round((rand() - 0.5) * 14);
      ctx.fillStyle = shade > 0 ? `rgba(255,250,240,${shade / 255})` : `rgba(20,24,32,${-shade / 255})`;
      ctx.fillRect(gx * cell + 2, gy * cell + 2, cell - 4, cell - 4);
    }
  }
  ctx.strokeStyle = grout;
  ctx.lineWidth = Math.max(2, Math.round(size / 140));
  for (let i = 0; i <= grid; i += 1) {
    const p = i * cell;
    ctx.beginPath();
    ctx.moveTo(p, 0);
    ctx.lineTo(p, size);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(0, p);
    ctx.lineTo(size, p);
    ctx.stroke();
  }

  if (stripe) {
    ctx.fillStyle = "#e8ab28";
    ctx.fillRect(0, 0, size, Math.round(size * 0.055));
    ctx.fillStyle = "#22262e";
    for (let sx = -size; sx < size * 2; sx += 36) {
      ctx.beginPath();
      ctx.moveTo(sx, 0);
      ctx.lineTo(sx + 18, 0);
      ctx.lineTo(sx + 4, Math.round(size * 0.055));
      ctx.lineTo(sx - 14, Math.round(size * 0.055));
      ctx.closePath();
      ctx.fill();
    }
  }

  // Subtle architectural micro-grain
  for (let n = 0; n < 700; n += 1) {
    const x = rand() * size;
    const y = rand() * size;
    ctx.fillStyle = rand() > 0.5 ? "rgba(255,255,255,0.035)" : "rgba(0,0,0,0.04)";
    ctx.fillRect(x, y, 2, 2);
  }

  const tex = new CanvasTexture(canvas);
  tex.wrapS = RepeatWrapping;
  tex.wrapT = RepeatWrapping;
  tex.colorSpace = SRGBColorSpace;
  tex.anisotropy = 4;
  textures.push(tex);
  return tex;
}

function makeScreenTexture(
  textures: Texture[],
  bg: string,
  accent: string,
  secondary: string,
  blueprint: boolean,
): CanvasTexture | null {
  const [canvas, ctx] = makeCanvas(256);
  if (!ctx) return null;
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, 256, 256);

  if (blueprint) {
    ctx.strokeStyle = "rgba(80,220,255,0.18)";
    ctx.lineWidth = 1;
    for (let i = 0; i <= 256; i += 16) {
      ctx.beginPath();
      ctx.moveTo(i, 0);
      ctx.lineTo(i, 256);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(0, i);
      ctx.lineTo(256, i);
      ctx.stroke();
    }
    ctx.strokeStyle = accent;
    ctx.lineWidth = 2.5;
    ctx.strokeRect(36, 42, 184, 172);
    ctx.beginPath();
    ctx.arc(128, 128, 54, 0, Math.PI * 2);
    ctx.stroke();
    ctx.strokeStyle = secondary;
    ctx.beginPath();
    ctx.moveTo(46, 128);
    ctx.lineTo(210, 128);
    ctx.moveTo(128, 52);
    ctx.lineTo(128, 204);
    ctx.stroke();
  } else {
    const rand = seeded(42);
    for (let row = 0; row < 16; row += 1) {
      const y = 18 + row * 14;
      const indent = (row % 3) * 14;
      const width = 44 + Math.floor(rand() * 120);
      ctx.fillStyle = row % 5 === 0 ? secondary : accent;
      ctx.globalAlpha = 0.72 + rand() * 0.25;
      ctx.fillRect(18 + indent, y, Math.min(220 - indent, width), 6);
    }
    ctx.globalAlpha = 1;
  }

  const tex = new CanvasTexture(canvas);
  tex.colorSpace = SRGBColorSpace;
  textures.push(tex);
  return tex;
}

function makeBrushedMetalBump(textures: Texture[], size: number): CanvasTexture | null {
  const [canvas, ctx] = makeCanvas(size);
  if (!ctx) return null;
  const rand = seeded(1337);
  ctx.fillStyle = "#808080";
  ctx.fillRect(0, 0, size, size);
  for (let y = 0; y < size; y += 2) {
    const v = 114 + Math.floor(rand() * 28);
    ctx.fillStyle = `rgb(${v},${v},${v})`;
    ctx.fillRect(0, y, size, 1);
  }
  const tex = new CanvasTexture(canvas);
  tex.wrapS = RepeatWrapping;
  tex.wrapT = RepeatWrapping;
  tex.colorSpace = LinearSRGBColorSpace;
  textures.push(tex);
  return tex;
}

export function createCampusMaterials(texSize: number): CampusMaterials {
  const textures: Texture[] = [];
  const materials: (MeshStandardMaterial | MeshPhysicalMaterial | MeshBasicMaterial)[] = [];
  const reg = <T extends MeshStandardMaterial | MeshPhysicalMaterial | MeshBasicMaterial>(m: T): T => {
    materials.push(m);
    return m;
  };

  const plazaTex = makeTileTexture(textures, texSize, "#c2b8a6", "#9a907f", 6, 11);
  if (plazaTex) plazaTex.repeat.set(6, 6);

  const deckTex = makeTileTexture(textures, texSize, "#aba59a", "#807b72", 4, 29);
  if (deckTex) deckTex.repeat.set(4, 4);

  const foundryTex = makeTileTexture(textures, texSize, "#343a45", "#22272f", 4, 71, true);
  if (foundryTex) foundryTex.repeat.set(3, 3);

  const metalBump = makeBrushedMetalBump(textures, Math.min(256, texSize));
  const codeTex = makeScreenTexture(textures, "#0b1a26", "#42e3ff", "#72f5a6", false);
  const blueprintTex = makeScreenTexture(textures, "#081c2e", "#52e4ff", "#ffcb5c", true);

  const plazaTile = reg(new MeshStandardMaterial({
    color: 0xffffff,
    ...(plazaTex ? { map: plazaTex } : {}),
    roughness: 0.78,
    metalness: 0.04,
  }));

  const deckConcrete = reg(new MeshStandardMaterial({
    color: 0xffffff,
    ...(deckTex ? { map: deckTex } : {}),
    roughness: 0.72,
    metalness: 0.08,
  }));

  const foundryFloor = reg(new MeshStandardMaterial({
    color: 0xffffff,
    ...(foundryTex ? { map: foundryTex } : {}),
    roughness: 0.62,
    metalness: 0.22,
  }));

  const darkSlate = reg(new MeshStandardMaterial({
    color: PALETTE.darkSlate,
    roughness: 0.64,
    metalness: 0.28,
    ...(metalBump ? { bumpMap: metalBump, bumpScale: 0.015 } : {}),
  }));

  const gunmetal = reg(new MeshStandardMaterial({
    color: PALETTE.gunmetal,
    roughness: 0.44,
    metalness: 0.68,
    ...(metalBump ? { bumpMap: metalBump, bumpScale: 0.012 } : {}),
  }));

  const ceramic = reg(new MeshStandardMaterial({
    color: PALETTE.ceramic,
    roughness: 0.34,
    metalness: 0.08,
  }));

  const ceramicAccent = reg(new MeshStandardMaterial({
    color: 0xd6cfc2,
    roughness: 0.42,
    metalness: 0.12,
  }));

  const brass = reg(new MeshStandardMaterial({
    color: PALETTE.brushedBrass,
    roughness: 0.32,
    metalness: 0.78,
    ...(metalBump ? { bumpMap: metalBump, bumpScale: 0.012 } : {}),
  }));

  const copper = reg(new MeshStandardMaterial({
    color: PALETTE.copper,
    roughness: 0.38,
    metalness: 0.72,
  }));

  const safetyYellow = reg(new MeshStandardMaterial({
    color: PALETTE.safetyYellow,
    roughness: 0.42,
    metalness: 0.26,
  }));

  const terracotta = reg(new MeshStandardMaterial({
    color: PALETTE.terracotta,
    roughness: 0.82,
    metalness: 0.04,
  }));

  const foliageLight = reg(new MeshStandardMaterial({
    color: PALETTE.foliageLight,
    roughness: 0.85,
    metalness: 0.0,
  }));

  const foliageDark = reg(new MeshStandardMaterial({
    color: PALETTE.foliageDark,
    roughness: 0.88,
    metalness: 0.0,
  }));

  const grass = reg(new MeshStandardMaterial({
    color: 0x48704a,
    roughness: 0.94,
    metalness: 0.0,
  }));

  const hillRock = reg(new MeshStandardMaterial({
    color: 0x5c6470,
    roughness: 0.92,
    metalness: 0.04,
  }));

  const water = reg(new MeshPhysicalMaterial({
    color: PALETTE.day.water,
    roughness: 0.24,
    metalness: 0.12,
    clearcoat: 0.55,
    clearcoatRoughness: 0.18,
  }));

  const glass = reg(new MeshPhysicalMaterial({
    color: PALETTE.glassTint,
    roughness: 0.12,
    metalness: 0.08,
    clearcoat: 0.75,
    transparent: true,
    opacity: 0.28,
    depthWrite: false,
    side: DoubleSide,
  }));

  const glassWarm = reg(new MeshPhysicalMaterial({
    color: 0xffd79e,
    roughness: 0.16,
    metalness: 0.06,
    clearcoat: 0.6,
    transparent: true,
    opacity: 0.2,
    depthWrite: false,
    side: DoubleSide,
  }));

  const makeHolo = (hex: number, opacity = 0.55) => reg(new MeshBasicMaterial({
    color: new Color(hex),
    transparent: true,
    opacity,
    blending: AdditiveBlending,
    depthWrite: false,
    side: DoubleSide,
  }));

  const makeConduit = (hex: number) => reg(new MeshBasicMaterial({
    color: new Color(hex),
    polygonOffset: true,
    polygonOffsetFactor: -2,
    polygonOffsetUnits: -2,
  }));

  const makeLamp = (hex: number) => reg(new MeshBasicMaterial({ color: new Color(hex) }));

  const screenCode = reg(new MeshBasicMaterial({
    ...(codeTex ? { map: codeTex } : {}),
    color: 0xffffff,
  }));

  const screenBlueprint = reg(new MeshBasicMaterial({
    ...(blueprintTex ? { map: blueprintTex } : {}),
    color: 0xffffff,
  }));

  return {
    plazaTile,
    deckConcrete,
    foundryFloor,
    darkSlate,
    gunmetal,
    ceramic,
    ceramicAccent,
    brass,
    copper,
    safetyYellow,
    terracotta,
    foliageLight,
    foliageDark,
    grass,
    hillRock,
    water,
    glass,
    glassWarm,
    holoCyan: makeHolo(0x42e4ff, 0.45),
    holoAmber: makeHolo(0xffbb3c, 0.5),
    holoEmerald: makeHolo(0x3af09c, 0.48),
    holoCrimson: makeHolo(0xff5245, 0.55),
    conduitCyan: makeConduit(0x3adcf5),
    conduitAmber: makeConduit(0xffb538),
    conduitEmerald: makeConduit(0x39e596),
    conduitCrimson: makeConduit(0xff5a4a),
    screenCode,
    screenBlueprint,
    lampWarm: makeLamp(0xffd27a),
    lampCyan: makeLamp(0x5ae8ff),
    lampEmerald: makeLamp(0x49f5a5),
    lampCrimson: makeLamp(0xff5a4a),
    dispose: () => {
      for (const m of materials) m.dispose();
      for (const t of textures) t.dispose();
    },
  };
}
