import { CanvasTexture, LinearFilter, LinearMipmapLinearFilter, NoColorSpace, RepeatWrapping, SRGBColorSpace } from "three";

/**
 * The Factory's surfaces, painted at start-up.
 *
 * No picture file is shipped: every surface is a small tileable field of
 * noise turned into colour, roughness and relief. That keeps the world's
 * weight in code and lets one palette (soot-dark bronze, rust, hot metal)
 * hold across every machine.
 */

/** A small deterministic generator, so a surface looks the same on every start. */
export function seeded(seed: number): () => number {
  let state = seed >>> 0 || 1;
  return () => {
    state ^= state << 13;
    state ^= state >>> 17;
    state ^= state << 5;
    return ((state >>> 0) % 1_000_003) / 1_000_003;
  };
}

/** A stable number in [0, 1) for a text, e.g. an order's colour from its id. */
export function hashUnit(text: string): number {
  let value = 2166136261;
  for (let index = 0; index < text.length; index += 1) {
    value ^= text.charCodeAt(index);
    value = Math.imul(value, 16777619);
  }
  return ((value >>> 0) % 100_000) / 100_000;
}

/**
 * Tileable noise in [0, 1]: several octaves of smoothed lattice values.
 * `stretchY` > 1 draws the grain out downwards, the way grime runs.
 */
export function noiseField(size: number, seed: number, baseCells: number, octaves: number, stretchY = 1): Float32Array {
  const field = new Float32Array(size * size);
  // Per column, the two lattice cells and the eased weight between them; the same for every row.
  const colA = new Int32Array(size);
  const colB = new Int32Array(size);
  const colS = new Float64Array(size);
  let amplitude = 1;
  let total = 0;
  for (let octave = 0; octave < octaves; octave += 1) {
    const cellsX = baseCells * 2 ** octave;
    const cellsY = Math.max(1, Math.round(cellsX / stretchY));
    const random = seeded(seed * 97 + octave * 131);
    const lattice = new Float32Array(cellsX * cellsY);
    for (let index = 0; index < lattice.length; index += 1) lattice[index] = random();
    for (let x = 0; x < size; x += 1) {
      const fx = (x / size) * cellsX;
      const x0 = Math.floor(fx);
      const tx = fx - x0;
      colA[x] = x0 % cellsX;
      colB[x] = (x0 + 1) % cellsX;
      colS[x] = tx * tx * (3 - 2 * tx);
    }
    for (let y = 0; y < size; y += 1) {
      const fy = (y / size) * cellsY;
      const y0 = Math.floor(fy);
      const ty = fy - y0;
      const sy = ty * ty * (3 - 2 * ty);
      const row0 = (y0 % cellsY) * cellsX;
      const row1 = ((y0 + 1) % cellsY) * cellsX;
      const out = y * size;
      for (let x = 0; x < size; x += 1) {
        const a = colA[x];
        const b = colB[x];
        const sx = colS[x];
        const t0 = lattice[row0 + a];
        const t1 = lattice[row1 + a];
        const top = t0 + (lattice[row0 + b] - t0) * sx;
        const bottom = t1 + (lattice[row1 + b] - t1) * sx;
        field[out + x] += (top + (bottom - top) * sy) * amplitude;
      }
    }
    total += amplitude;
    amplitude *= 0.5;
  }
  for (let index = 0; index < field.length; index += 1) field[index] /= total;
  return field;
}

type Rgb = readonly [number, number, number];

function mix(a: Rgb, b: Rgb, t: number): Rgb {
  return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
}

function canvasOf(size: number): { canvas: HTMLCanvasElement; context: CanvasRenderingContext2D } {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("factory: no 2d canvas");
  return { canvas, context };
}

function tiled(canvas: HTMLCanvasElement, colour: boolean): CanvasTexture {
  const texture = new CanvasTexture(canvas);
  texture.wrapS = texture.wrapT = RepeatWrapping;
  texture.colorSpace = colour ? SRGBColorSpace : NoColorSpace;
  texture.minFilter = LinearMipmapLinearFilter;
  texture.magFilter = LinearFilter;
  texture.anisotropy = 4;
  return texture;
}

export interface SurfaceSpec {
  seed: number;
  /** Colour in the hollows and on the ridges of the grain, 0–255. */
  dark: Rgb;
  light: Rgb;
  /** A second colour that blooms in patches (rust, verdigris, soot). */
  stain?: Rgb;
  stainAmount?: number;
  /** Roughness at the hollows and at the ridges, 0–1. */
  roughLow: number;
  roughHigh: number;
  /** How deep the relief reads. */
  relief: number;
  cells?: number;
  /** Grime drawn out downwards. */
  streak?: number;
}

export interface SurfaceMaps {
  map: CanvasTexture;
  roughnessMap: CanvasTexture;
  normalMap: CanvasTexture;
}

/** Colour, roughness and relief for one kind of metal or rock. */
export function paintSurface(spec: SurfaceSpec, size: number): SurfaceMaps {
  const grain = noiseField(size, spec.seed, spec.cells ?? 6, 5);
  const patches = noiseField(size, spec.seed + 7, 3, 3);
  const streaks = spec.streak ? noiseField(size, spec.seed + 13, 24, 2, spec.streak) : null;
  const height = new Float32Array(size * size);
  const colour = canvasOf(size);
  const rough = canvasOf(size);
  const colourData = colour.context.createImageData(size, size);
  const roughData = rough.context.createImageData(size, size);
  const stainAmount = spec.stainAmount ?? 0;
  for (let index = 0; index < size * size; index += 1) {
    const g = grain[index];
    const streak = streaks ? (streaks[index] - 0.5) * 0.5 : 0;
    const level = Math.min(1, Math.max(0, g + streak));
    height[index] = level;
    let rgb = mix(spec.dark, spec.light, level * level);
    const stain = Math.min(1, Math.max(0, (patches[index] - (1 - stainAmount)) * 6));
    if (spec.stain && stain > 0) rgb = mix(rgb, spec.stain, stain * (0.55 + 0.45 * g));
    const at = index * 4;
    colourData.data[at] = rgb[0];
    colourData.data[at + 1] = rgb[1];
    colourData.data[at + 2] = rgb[2];
    colourData.data[at + 3] = 255;
    const roughness = spec.roughLow + (spec.roughHigh - spec.roughLow) * (1 - level) + stain * 0.25;
    const value = Math.min(255, Math.max(0, roughness * 255));
    // Roughness is read from green, metalness from blue: a stained patch is less of a metal.
    roughData.data[at] = 255;
    roughData.data[at + 1] = value;
    roughData.data[at + 2] = 255 - stain * 150;
    roughData.data[at + 3] = 255;
  }
  colour.context.putImageData(colourData, 0, 0);
  rough.context.putImageData(roughData, 0, 0);
  return { map: tiled(colour.canvas, true), roughnessMap: tiled(rough.canvas, false), normalMap: normalFrom(height, size, spec.relief) };
}

/** A relief map from a height field. */
function normalFrom(height: Float32Array, size: number, strength: number): CanvasTexture {
  const { canvas, context } = canvasOf(size);
  const data = context.createImageData(size, size);
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const left = height[y * size + ((x + size - 1) % size)];
      const right = height[y * size + ((x + 1) % size)];
      const up = height[((y + size - 1) % size) * size + x];
      const down = height[((y + 1) % size) * size + x];
      const dx = (left - right) * strength;
      const dy = (up - down) * strength;
      const length = Math.hypot(dx, dy, 1);
      const at = (y * size + x) * 4;
      data.data[at] = (dx / length * 0.5 + 0.5) * 255;
      data.data[at + 1] = (dy / length * 0.5 + 0.5) * 255;
      data.data[at + 2] = (1 / length * 0.5 + 0.5) * 255;
      data.data[at + 3] = 255;
    }
  }
  context.putImageData(data, 0, 0);
  return tiled(canvas, false);
}

/** A walkway's open grating: bars with holes between them. One tile is 25 cm. */
export function paintGrating(size: number): CanvasTexture {
  const { canvas, context } = canvasOf(size);
  context.clearRect(0, 0, size, size);
  const cells = 4;
  const cell = size / cells;
  const bar = cell * 0.2;
  const grain = noiseField(size, 41, 8, 3);
  const data = context.createImageData(size, size);
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const onBar = x % cell < bar || y % cell < bar * 0.7;
      const at = (y * size + x) * 4;
      const tone = 26 + grain[y * size + x] * 34;
      data.data[at] = tone * 1.12;
      data.data[at + 1] = tone * 0.86;
      data.data[at + 2] = tone * 0.6;
      data.data[at + 3] = onBar ? 255 : 0;
    }
  }
  context.putImageData(data, 0, 0);
  const texture = tiled(canvas, true);
  texture.anisotropy = 8;
  return texture;
}

/** Worn warning stripes for edges and moving parts. */
export function paintHazard(size: number): CanvasTexture {
  const { canvas, context } = canvasOf(size);
  context.fillStyle = "#17130f";
  context.fillRect(0, 0, size, size);
  context.fillStyle = "#b07a16";
  const stripe = size / 4;
  for (let offset = -size; offset < size * 2; offset += stripe * 2) {
    context.beginPath();
    context.moveTo(offset, 0);
    context.lineTo(offset + stripe, 0);
    context.lineTo(offset + stripe - size, size);
    context.lineTo(offset - size, size);
    context.closePath();
    context.fill();
  }
  const wear = noiseField(size, 5, 10, 4);
  const data = context.getImageData(0, 0, size, size);
  for (let index = 0; index < size * size; index += 1) {
    const keep = 0.45 + wear[index] * 0.75;
    data.data[index * 4] *= keep;
    data.data[index * 4 + 1] *= keep;
    data.data[index * 4 + 2] *= keep;
  }
  context.putImageData(data, 0, 0);
  return tiled(canvas, true);
}

/** A conveyor's belt: dark rubber with a cross rib every quarter tile, so its travel is visible. */
export function paintBelt(size: number): CanvasTexture {
  const { canvas, context } = canvasOf(size);
  const grain = noiseField(size, 23, 12, 4);
  const data = context.createImageData(size, size);
  const rib = size / 4;
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const onRib = y % rib < rib * 0.16;
      const edge = x < size * 0.06 || x > size * 0.94;
      const tone = (onRib ? 46 : 24) + grain[y * size + x] * 22 + (edge ? 26 : 0);
      const at = (y * size + x) * 4;
      data.data[at] = tone * 1.05;
      data.data[at + 1] = tone * 0.95;
      data.data[at + 2] = tone * 0.88;
      data.data[at + 3] = 255;
    }
  }
  context.putImageData(data, 0, 0);
  return tiled(canvas, true);
}

/** Molten metal seen from above: bright veins in a darker crust, tileable. */
export function paintMolten(size: number): CanvasTexture {
  const { canvas, context } = canvasOf(size);
  const veins = noiseField(size, 77, 4, 5);
  const crust = noiseField(size, 79, 9, 3);
  const data = context.createImageData(size, size);
  for (let index = 0; index < size * size; index += 1) {
    const vein = 1 - Math.abs(veins[index] - 0.5) * 2;
    const heat = Math.min(1, Math.max(0, vein * vein * 1.5 - crust[index] * 0.45));
    const at = index * 4;
    data.data[at] = 70 + heat * 185;
    data.data[at + 1] = 12 + heat * heat * 170;
    data.data[at + 2] = 4 + heat * heat * heat * 90;
    data.data[at + 3] = 255;
  }
  context.putImageData(data, 0, 0);
  return tiled(canvas, true);
}

/** A soft round glow for lamps, sparks and haze sheets. */
export function paintGlow(size: number, inner = "rgba(255,255,255,1)", outer = "rgba(255,255,255,0)"): CanvasTexture {
  const { canvas, context } = canvasOf(size);
  const gradient = context.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  gradient.addColorStop(0, inner);
  gradient.addColorStop(0.35, inner.replace(/[\d.]+\)$/, "0.45)"));
  gradient.addColorStop(1, outer);
  context.fillStyle = gradient;
  context.fillRect(0, 0, size, size);
  const texture = new CanvasTexture(canvas);
  texture.colorSpace = SRGBColorSpace;
  return texture;
}

/** A patchy sheet of haze: where it is thick and where the shaft shows through. */
export function paintHaze(size: number, seed: number): CanvasTexture {
  const { canvas, context } = canvasOf(size);
  const clouds = noiseField(size, seed, 3, 5);
  const data = context.createImageData(size, size);
  const half = size / 2;
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const fromCentre = Math.hypot(x - half, y - half) / half;
      const fade = Math.max(0, 1 - fromCentre * fromCentre);
      const at = (y * size + x) * 4;
      data.data[at] = 255;
      data.data[at + 1] = 255;
      data.data[at + 2] = 255;
      data.data[at + 3] = Math.max(0, clouds[y * size + x] - 0.3) * 1.5 * fade * 255;
    }
  }
  context.putImageData(data, 0, 0);
  const texture = new CanvasTexture(canvas);
  texture.colorSpace = SRGBColorSpace;
  return texture;
}
