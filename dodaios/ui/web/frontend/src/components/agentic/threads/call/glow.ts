import type { Light } from "./callLight";

type Rgb = readonly [number, number, number];
export interface GlowColours { person: Rgb; agent: Rgb; agentEdge: Rgb }

export const GLOW_W = 680;
/** Reaches this far above the message box; the box covers the rest. */
export const GLOW_H = 124;

/** Below this the light is too faint for grain, and half the frames will do. */
export const FAINT = 0.07;

/** Three soft lobes, each off centre, with its own width, strength and slow drift. */
const LOBES = [
  { x: -104, width: 92, strength: 1, drift: 46, pace: 0.19, edge: false },
  { x: 22, width: 104, strength: 0.62, drift: 58, pace: 0.13, edge: true },
  { x: 132, width: 84, strength: 0.42, drift: 40, pace: 0.23, edge: false },
] as const;

/** Thrown once; every picture starts reading it somewhere else. */
const NOISE = Float32Array.from({ length: 1 << 16 }, Math.random);

const mix = (a: Rgb, b: Rgb, share: number): Rgb => [a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share, a[2] + (b[2] - a[2]) * share];

/**
 * The glow behind the message box: lobes of light around a line `lift` pixels
 * above its top edge, with film grain that is thrown anew on every call. Only
 * the opacity follows the voice; the shape drifts on its own.
 */
export function drawGlow(image: ImageData, light: Light, colours: GlowColours, s: number, lift: number): void {
  const main = mix(colours.person, colours.agent, light.agent);
  const edge = mix(colours.person, colours.agentEdge, light.agent);
  const body = new Float32Array(GLOW_W);
  const tint = new Uint32Array(GLOW_W);
  for (let x = 0; x < GLOW_W; x++) {
    let atEdge = 0;
    for (const [i, lobe] of LOBES.entries()) {
      const at = GLOW_W / 2 + lobe.x + lobe.drift * Math.sin(s * lobe.pace + i);
      const here = lobe.strength * (0.85 + 0.15 * Math.sin(s * 0.7 + 2 * i)) * Math.exp(-(((x - at) / lobe.width) ** 2));
      body[x] += here;
      if (lobe.edge) atEdge = here;
    }
    const [r, g, b] = mix(main, edge, atEdge / (body[x] + 1e-6));
    tint[x] = r | (g << 8) | (b << 16);
    // Nothing is left at the picture's own edges, wherever the lobes drifted.
    body[x] = Math.min(1, body[x]) * Math.sin(Math.PI * (x + 0.5) / GLOW_W) ** 0.7;
  }
  const grain = light.glow > FAINT ? 0.01 + 0.05 * light.glow : 0;
  // One write per pixel: every platform the app runs on stores the bytes as RGBA from the low end.
  const px = new Uint32Array(image.data.buffer);
  let throwAt = Math.floor(Math.random() * NOISE.length);
  for (let y = 0, at = 0; y < GLOW_H; y++) {
    const row = 255 * light.glow * Math.exp(-(Math.abs((GLOW_H - lift - y) / 50) ** 2.2));
    for (let x = 0; x < GLOW_W; x++, at++) {
      const noise = NOISE[throwAt++ & 0xffff];
      // The odd fraction is thrown too, or the faint light would show rings.
      px[at] = tint[x] | ((row * body[x] * (noise < grain ? 1.5 : 1) + noise) << 24);
    }
  }
}
