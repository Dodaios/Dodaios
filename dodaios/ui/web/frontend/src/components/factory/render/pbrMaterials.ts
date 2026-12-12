import {
  CanvasTexture,
  Color,
  LinearFilter,
  LinearMipmapLinearFilter,
  MeshBasicMaterial,
  MeshPhysicalMaterial,
  MeshStandardMaterial,
  NoColorSpace,
  RepeatWrapping,
  SRGBColorSpace,
  type Texture,
} from "three";

/**
 * Studio-Grade Procedural PBR Texture & Material Library for the Precision Gigafactory.
 *
 * Every primary architectural and robotics surface carries true multi-channel
 * PBR textures (Albedo + Tangent-Space Normal Map computed via Sobel gradient +
 * Roughness Map) with proper world-scaled UVs and anisotropic filtering — zero
 * 1D palette strips and zero UV destruction.
 */

export interface FactoryPbrMaterials {
  readonly floorEpoxy: MeshPhysicalMaterial;
  readonly wallPanel: MeshStandardMaterial;
  readonly ceilingDeck: MeshStandardMaterial;
  readonly titaniumDark: MeshStandardMaterial;
  readonly aluminumBrushed: MeshStandardMaterial;
  readonly chassisWhite: MeshPhysicalMaterial;
  readonly safetyAmber: MeshPhysicalMaterial;
  readonly beltRubberBase: MeshStandardMaterial;
  readonly pcbSubstrate: MeshStandardMaterial;
  readonly cleanGlass: MeshPhysicalMaterial;
  readonly darkGlass: MeshPhysicalMaterial;
  readonly cableRubber: MeshStandardMaterial;
  readonly chromeRod: MeshStandardMaterial;
  readonly skylightGlow: MeshBasicMaterial;
  readonly laserCyan: MeshBasicMaterial;
  readonly weldAmber: MeshBasicMaterial;
  readonly statusGreen: MeshStandardMaterial;
  readonly statusRed: MeshStandardMaterial;
  readonly statusAmber: MeshStandardMaterial;
  readonly subagentBlue: MeshStandardMaterial;
  readonly contactShadow: MeshBasicMaterial;
  createBeltMaterial(): MeshStandardMaterial;
  dispose(): void;
}

function hash2(x: number, y: number, seed: number): number {
  let n = Math.imul(x, 374761393) + Math.imul(y, 668265263) + Math.imul(seed, 1442695041);
  n = (n ^ (n >>> 13)) * 1274126177;
  return ((n ^ (n >>> 16)) >>> 0) / 4294967295;
}

function makeCanvas(size: number): [HTMLCanvasElement, CanvasRenderingContext2D] | null {
  if (typeof document === "undefined") return null;
  const c = document.createElement("canvas");
  c.width = c.height = size;
  const ctx = c.getContext("2d");
  return ctx ? [c, ctx] : null;
}

function configureTex(canvas: HTMLCanvasElement, srgb: boolean, repeatX = 1, repeatY = 1): CanvasTexture {
  const tex = new CanvasTexture(canvas);
  tex.wrapS = RepeatWrapping;
  tex.wrapT = RepeatWrapping;
  tex.repeat.set(repeatX, repeatY);
  tex.colorSpace = srgb ? SRGBColorSpace : NoColorSpace;
  tex.minFilter = LinearMipmapLinearFilter;
  tex.magFilter = LinearFilter;
  tex.anisotropy = 8;
  tex.needsUpdate = true;
  return tex;
}

/** Build a true tangent-space normal map from a tileable scalar height field `[0..1]`. */
function heightToNormalTexture(
  height: Float32Array,
  size: number,
  strength: number,
  repeatX = 1,
  repeatY = 1,
): CanvasTexture | null {
  const made = makeCanvas(size);
  if (!made) return null;
  const [canvas, ctx] = made;
  const img = ctx.createImageData(size, size);
  const d = img.data;
  const mask = size - 1;
  const at = (x: number, y: number) => height[((y & mask) * size) + (x & mask)];

  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const tl = at(x - 1, y - 1);
      const t = at(x, y - 1);
      const tr = at(x + 1, y - 1);
      const l = at(x - 1, y);
      const r = at(x + 1, y);
      const bl = at(x - 1, y + 1);
      const b = at(x, y + 1);
      const br = at(x + 1, y + 1);

      const dx = (tr + 2 * r + br - (tl + 2 * l + bl)) * strength;
      const dy = (bl + 2 * b + br - (tl + 2 * t + tr)) * strength;
      const dz = 1.0;
      const invLen = 1 / Math.hypot(dx, dy, dz);
      const o = (y * size + x) * 4;
      d[o] = Math.round(((-dx * invLen) * 0.5 + 0.5) * 255);
      d[o + 1] = Math.round(((-dy * invLen) * 0.5 + 0.5) * 255);
      d[o + 2] = Math.round(((dz * invLen) * 0.5 + 0.5) * 255);
      d[o + 3] = 255;
    }
  }
  ctx.putImageData(img, 0, 0);
  return configureTex(canvas, false, repeatX, repeatY);
}

function smoothValueNoise(x: number, y: number, cells: number, size: number, seed: number): number {
  const fx = (x / size) * cells;
  const fy = (y / size) * cells;
  const ix = Math.floor(fx);
  const iy = Math.floor(fy);
  const tx = fx - ix;
  const ty = fy - iy;
  const ux = tx * tx * (3 - 2 * tx);
  const uy = ty * ty * (3 - 2 * ty);
  const x0 = ((ix % cells) + cells) % cells;
  const x1 = (x0 + 1) % cells;
  const y0 = ((iy % cells) + cells) % cells;
  const y1 = (y0 + 1) % cells;
  const a = hash2(x0, y0, seed);
  const b = hash2(x1, y0, seed);
  const c = hash2(x0, y1, seed);
  const d = hash2(x1, y1, seed);
  return (a + (b - a) * ux) * (1 - uy) + (c + (d - c) * ux) * uy;
}

function buildEpoxyConcreteMaps(
  size: number,
  textures: Texture[],
): { map: CanvasTexture; normalMap: CanvasTexture; roughnessMap: CanvasTexture } | null {
  const aMade = makeCanvas(size);
  const rMade = makeCanvas(size);
  if (!aMade || !rMade) return null;
  const [aCan, aCtx] = aMade;
  const [rCan, rCtx] = rMade;

  const height = new Float32Array(size * size);
  const aImg = aCtx.createImageData(size, size);
  const rImg = rCtx.createImageData(size, size);

  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const idx = y * size + x;
      const fbm =
        smoothValueNoise(x, y, 4, size, 11) * 0.52 +
        smoothValueNoise(x, y, 8, size, 23) * 0.30 +
        smoothValueNoise(x, y, 16, size, 37) * 0.18;
      // Clean architectural 2x2 concrete expansion slab seams per tile
      const half = size >> 1;
      const seamX = x % half < 2 || half - (x % half) < 2;
      const seamY = y % half < 2 || half - (y % half) < 2;
      const isSeam = seamX || seamY;

      height[idx] = isSeam ? 0.20 : 0.62 + (fbm - 0.5) * 0.14;
      const base = isSeam ? 34 : Math.round(52 + fbm * 18);
      const o = idx * 4;
      aImg.data[o] = base;
      aImg.data[o + 1] = base + 5;
      aImg.data[o + 2] = base + 12;
      aImg.data[o + 3] = 255;

      const rough = isSeam ? 215 : Math.round(108 + fbm * 46);
      rImg.data[o] = rImg.data[o + 1] = rImg.data[o + 2] = rough;
      rImg.data[o + 3] = 255;
    }
  }
  aCtx.putImageData(aImg, 0, 0);
  rCtx.putImageData(rImg, 0, 0);

  const map = configureTex(aCan, true, 14, 9);
  const roughnessMap = configureTex(rCan, false, 14, 9);
  const normalMap = heightToNormalTexture(height, size, 0.55, 14, 9);
  if (!normalMap) return null;
  textures.push(map, roughnessMap, normalMap);
  return { map, normalMap, roughnessMap };
}

function buildBrushedMetalMaps(
  size: number,
  textures: Texture[],
): { normalMap: CanvasTexture; roughnessMap: CanvasTexture } | null {
  const rMade = makeCanvas(size);
  if (!rMade) return null;
  const [rCan, rCtx] = rMade;
  const height = new Float32Array(size * size);
  const rImg = rCtx.createImageData(size, size);

  for (let y = 0; y < size; y += 1) {
    const band = smoothValueNoise(0, y, 24, size, 71);
    for (let x = 0; x < size; x += 1) {
      const idx = y * size + x;
      const streak = smoothValueNoise(x, y, 6, size, 89) * 0.35 + band * 0.65;
      height[idx] = 0.5 + (streak - 0.5) * 0.3;
      const o = idx * 4;
      const rough = Math.round(135 + streak * 45);
      rImg.data[o] = rImg.data[o + 1] = rImg.data[o + 2] = rough;
      rImg.data[o + 3] = 255;
    }
  }
  rCtx.putImageData(rImg, 0, 0);
  const roughnessMap = configureTex(rCan, false, 2, 2);
  const normalMap = heightToNormalTexture(height, size, 0.22, 2, 2);
  if (!normalMap) return null;
  textures.push(roughnessMap, normalMap);
  return { normalMap, roughnessMap };
}

function buildConveyorBeltMaps(
  size: number,
  textures: Texture[],
): { map: CanvasTexture; normalMap: CanvasTexture; roughnessMap: CanvasTexture } | null {
  const aMade = makeCanvas(size);
  const rMade = makeCanvas(size);
  if (!aMade || !rMade) return null;
  const [aCan, aCtx] = aMade;
  const [rCan, rCtx] = rMade;

  aCtx.fillStyle = "#181d24";
  aCtx.fillRect(0, 0, size, size);
  rCtx.fillStyle = "#b8b8b8";
  rCtx.fillRect(0, 0, size, size);

  // Subtle center wear track + yellow edge safety pinstripes + raised rubber grip cleats
  aCtx.fillStyle = "#202731";
  aCtx.fillRect(0, size * 0.14, size, size * 0.72);
  aCtx.fillStyle = "#c98b18";
  aCtx.fillRect(0, size * 0.04, size, size * 0.03);
  aCtx.fillRect(0, size * 0.93, size, size * 0.03);

  const cleatCount = 8;
  const step = size / cleatCount;
  const height = new Float32Array(size * size);
  height.fill(0.4);

  for (let i = 0; i < cleatCount; i += 1) {
    const cx = Math.floor(i * step);
    aCtx.fillStyle = "#2b3340";
    aCtx.fillRect(cx, size * 0.1, Math.max(4, step * 0.18), size * 0.8);
    aCtx.fillStyle = "#0e1217";
    aCtx.fillRect(cx + Math.max(4, step * 0.18), size * 0.1, 3, size * 0.8);

    rCtx.fillStyle = "#8e8e8e";
    rCtx.fillRect(cx, size * 0.1, Math.max(4, step * 0.18), size * 0.8);

    const w = Math.max(4, Math.floor(step * 0.18));
    for (let y = Math.floor(size * 0.1); y < Math.floor(size * 0.9); y += 1) {
      for (let dx = 0; dx < w; dx += 1) {
        height[y * size + ((cx + dx) % size)] = 0.88;
      }
    }
  }

  const map = configureTex(aCan, true, 6, 1);
  const roughnessMap = configureTex(rCan, false, 6, 1);
  const normalMap = heightToNormalTexture(height, size, 1.8, 6, 1);
  if (!normalMap) return null;
  textures.push(map, roughnessMap, normalMap);
  return { map, normalMap, roughnessMap };
}

function buildPcbMaps(
  size: number,
  textures: Texture[],
): { map: CanvasTexture; normalMap: CanvasTexture } | null {
  const made = makeCanvas(size);
  if (!made) return null;
  const [canvas, ctx] = made;
  ctx.fillStyle = "#0e2421";
  ctx.fillRect(0, 0, size, size);

  const height = new Float32Array(size * size);
  height.fill(0.35);

  // Precision etched gold/copper circuit traces and mounting pads
  ctx.strokeStyle = "#1f6b5e";
  ctx.lineWidth = 2;
  const pitch = size / 16;
  for (let i = 1; i < 16; i += 1) {
    const p = i * pitch;
    ctx.beginPath();
    ctx.moveTo(0, p);
    ctx.lineTo(size, p);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(p, 0);
    ctx.lineTo(p, size);
    ctx.stroke();
  }

  ctx.strokeStyle = "#d6a449";
  ctx.lineWidth = 3;
  for (let i = 0; i < 24; i += 1) {
    const x0 = Math.floor(hash2(i, 1, 99) * 14 + 1) * pitch;
    const y0 = Math.floor(hash2(i, 2, 99) * 14 + 1) * pitch;
    const x1 = Math.floor(hash2(i, 3, 99) * 14 + 1) * pitch;
    ctx.beginPath();
    ctx.moveTo(x0, y0);
    ctx.lineTo(x1, y0);
    ctx.stroke();
    ctx.fillStyle = "#f2c56b";
    ctx.beginPath();
    ctx.arc(x0, y0, 4.5, 0, Math.PI * 2);
    ctx.fill();
  }

  const map = configureTex(canvas, true, 1, 1);
  const normalMap = heightToNormalTexture(height, size, 0.8, 1, 1);
  if (!normalMap) return null;
  textures.push(map, normalMap);
  return { map, normalMap };
}

function buildWallPanelMaps(
  size: number,
  textures: Texture[],
): { map: CanvasTexture; normalMap: CanvasTexture } | null {
  const made = makeCanvas(size);
  if (!made) return null;
  const [canvas, ctx] = made;
  ctx.fillStyle = "#2b323e";
  ctx.fillRect(0, 0, size, size);
  const height = new Float32Array(size * size);
  height.fill(0.6);

  // Horizontal architectural acoustic/titanium cladding seams
  const bands = 4;
  const bh = size / bands;
  for (let i = 0; i < bands; i += 1) {
    const y = Math.floor(i * bh);
    ctx.fillStyle = "#191e27";
    ctx.fillRect(0, y, size, 5);
    ctx.fillStyle = "#3c4656";
    ctx.fillRect(0, y + 5, size, 2);
    for (let row = y; row < Math.min(size, y + 5); row += 1) {
      for (let x = 0; x < size; x += 1) height[row * size + x] = 0.15;
    }
  }
  // Vertical panel joint
  ctx.fillStyle = "#1a2029";
  ctx.fillRect(size >> 1, 0, 4, size);

  const map = configureTex(canvas, true, 8, 2);
  const normalMap = heightToNormalTexture(height, size, 1.2, 8, 2);
  if (!normalMap) return null;
  textures.push(map, normalMap);
  return { map, normalMap };
}

function buildContactShadowTexture(textures: Texture[]): CanvasTexture | null {
  const made = makeCanvas(128);
  if (!made) return null;
  const [canvas, ctx] = made;
  const g = ctx.createRadialGradient(64, 64, 14, 64, 64, 62);
  g.addColorStop(0, "rgba(4, 7, 12, 0.56)");
  g.addColorStop(0.55, "rgba(4, 7, 12, 0.28)");
  g.addColorStop(1, "rgba(4, 7, 12, 0.0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 128, 128);
  const tex = new CanvasTexture(canvas);
  tex.colorSpace = SRGBColorSpace;
  tex.needsUpdate = true;
  textures.push(tex);
  return tex;
}

export function createFactoryPbrMaterials(texSize: 256 | 512): FactoryPbrMaterials {
  const textures: Texture[] = [];
  const materials: (MeshStandardMaterial | MeshPhysicalMaterial | MeshBasicMaterial)[] = [];
  const track = <T extends MeshStandardMaterial | MeshPhysicalMaterial | MeshBasicMaterial>(m: T): T => {
    materials.push(m);
    return m;
  };

  const floorMaps = buildEpoxyConcreteMaps(texSize, textures);
  const metalMaps = buildBrushedMetalMaps(texSize, textures);
  const beltMaps = buildConveyorBeltMaps(texSize, textures);
  const pcbMaps = buildPcbMaps(Math.min(512, texSize), textures);
  const wallMaps = buildWallPanelMaps(texSize, textures);
  const shadowTex = buildContactShadowTexture(textures);

  const floorEpoxy = track(
    new MeshPhysicalMaterial({
      color: "#b4c0d0",
      map: floorMaps?.map ?? null,
      normalMap: floorMaps?.normalMap ?? null,
      roughnessMap: floorMaps?.roughnessMap ?? null,
      roughness: 0.50,
      metalness: 0.06,
      clearcoat: 0.18,
      clearcoatRoughness: 0.34,
      envMapIntensity: 0.78,
    }),
  );

  const wallPanel = track(
    new MeshStandardMaterial({
      color: "#c5d0df",
      map: wallMaps?.map ?? null,
      normalMap: wallMaps?.normalMap ?? null,
      roughness: 0.64,
      metalness: 0.16,
      envMapIntensity: 0.72,
    }),
  );

  const ceilingDeck = track(
    new MeshStandardMaterial({
      color: "#1a202b",
      roughness: 0.74,
      metalness: 0.32,
      envMapIntensity: 0.6,
    }),
  );

  const titaniumDark = track(
    new MeshStandardMaterial({
      color: "#232b38",
      normalMap: metalMaps?.normalMap ?? null,
      roughnessMap: metalMaps?.roughnessMap ?? null,
      metalness: 0.76,
      roughness: 0.44,
      envMapIntensity: 0.92,
    }),
  );

  const aluminumBrushed = track(
    new MeshStandardMaterial({
      color: "#b5c1d0",
      normalMap: metalMaps?.normalMap ?? null,
      roughnessMap: metalMaps?.roughnessMap ?? null,
      metalness: 0.82,
      roughness: 0.34,
      envMapIntensity: 0.95,
    }),
  );

  const chassisWhite = track(
    new MeshPhysicalMaterial({
      color: "#cfd8e3",
      metalness: 0.10,
      roughness: 0.40,
      clearcoat: 0.22,
      clearcoatRoughness: 0.28,
      envMapIntensity: 0.82,
    }),
  );

  const safetyAmber = track(
    new MeshPhysicalMaterial({
      color: "#e6920c",
      metalness: 0.16,
      roughness: 0.36,
      clearcoat: 0.26,
      clearcoatRoughness: 0.24,
      envMapIntensity: 0.88,
    }),
  );

  const beltRubberBase = track(
    new MeshStandardMaterial({
      color: "#ffffff",
      map: beltMaps?.map ?? null,
      normalMap: beltMaps?.normalMap ?? null,
      roughnessMap: beltMaps?.roughnessMap ?? null,
      metalness: 0.06,
      roughness: 0.78,
      envMapIntensity: 0.65,
    }),
  );

  const pcbSubstrate = track(
    new MeshStandardMaterial({
      color: "#ffffff",
      map: pcbMaps?.map ?? null,
      normalMap: pcbMaps?.normalMap ?? null,
      metalness: 0.32,
      roughness: 0.38,
      envMapIntensity: 1.1,
    }),
  );

  const cleanGlass = track(
    new MeshPhysicalMaterial({
      color: "#c8eef8",
      metalness: 0.06,
      roughness: 0.05,
      transparent: true,
      opacity: 0.22,
      depthWrite: false,
      envMapIntensity: 1.85,
      reflectivity: 0.9,
    }),
  );

  const darkGlass = track(
    new MeshPhysicalMaterial({
      color: "#111b26",
      metalness: 0.2,
      roughness: 0.08,
      clearcoat: 0.9,
      clearcoatRoughness: 0.06,
      envMapIntensity: 1.6,
    }),
  );

  const cableRubber = track(
    new MeshStandardMaterial({
      color: "#14181f",
      metalness: 0.08,
      roughness: 0.82,
    }),
  );

  const chromeRod = track(
    new MeshStandardMaterial({
      color: "#e2eaf4",
      metalness: 0.96,
      roughness: 0.12,
      envMapIntensity: 1.6,
    }),
  );

  const skylightGlow = track(
    new MeshBasicMaterial({ color: new Color(1.65, 1.82, 2.05), toneMapped: false }),
  );
  const laserCyan = track(
    new MeshBasicMaterial({ color: new Color(0.2, 2.2, 2.5), toneMapped: false }),
  );
  const weldAmber = track(
    new MeshBasicMaterial({ color: new Color(2.8, 1.6, 0.35), toneMapped: false }),
  );
  const statusGreen = track(
    new MeshStandardMaterial({
      color: "#22c55e",
      emissive: new Color("#10b981"),
      emissiveIntensity: 1.65,
      roughness: 0.2,
      toneMapped: false,
    }),
  );
  const statusRed = track(
    new MeshStandardMaterial({
      color: "#ef4444",
      emissive: new Color("#ef4444"),
      emissiveIntensity: 1.85,
      roughness: 0.2,
      toneMapped: false,
    }),
  );
  const statusAmber = track(
    new MeshStandardMaterial({
      color: "#f59e0b",
      emissive: new Color("#f59e0b"),
      emissiveIntensity: 1.75,
      roughness: 0.2,
      toneMapped: false,
    }),
  );
  const subagentBlue = track(
    new MeshStandardMaterial({
      color: "#38bdf8",
      emissive: new Color("#0ea5e9"),
      emissiveIntensity: 1.55,
      roughness: 0.2,
      toneMapped: false,
    }),
  );
  const contactShadow = track(
    new MeshBasicMaterial({
      map: shadowTex,
      transparent: true,
      opacity: 0.85,
      depthWrite: false,
    }),
  );

  return {
    floorEpoxy,
    wallPanel,
    ceilingDeck,
    titaniumDark,
    aluminumBrushed,
    chassisWhite,
    safetyAmber,
    beltRubberBase,
    pcbSubstrate,
    cleanGlass,
    darkGlass,
    cableRubber,
    chromeRod,
    skylightGlow,
    laserCyan,
    weldAmber,
    statusGreen,
    statusRed,
    statusAmber,
    subagentBlue,
    contactShadow,
    createBeltMaterial(): MeshStandardMaterial {
      const cloned = beltRubberBase.clone();
      if (beltMaps) {
        const m = beltMaps.map.clone();
        const n = beltMaps.normalMap.clone();
        const r = beltMaps.roughnessMap.clone();
        m.needsUpdate = n.needsUpdate = r.needsUpdate = true;
        cloned.map = m;
        cloned.normalMap = n;
        cloned.roughnessMap = r;
        textures.push(m, n, r);
      }
      materials.push(cloned);
      return cloned;
    },
    dispose(): void {
      for (const m of materials) m.dispose();
      for (const t of textures) t.dispose();
    },
  };
}
