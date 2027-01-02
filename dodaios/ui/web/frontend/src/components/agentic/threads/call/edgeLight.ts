type Rgb = readonly [number, number, number];
export interface EdgeColours { person: Rgb; agent: Rgb; agentEnd: Rgb }

/** Brightness and speaker (0: the person, 1: the agent) at one moment. */
export interface Moment { glow: number; agent: number }

/** How far the light reaches out of the message box, and into it, in pixels. */
export const REACH = 26;
const DEPTH = 15;
/** The corners of the message box (`rounded-[20px]`). */
const RADIUS = 20;
/** The way from the middle of the top edge to the middle of the bottom edge, in steps. */
const STEPS = 256;

/**
 * Every lit pixel of a box this size: how much of the bright line and of the
 * soft light it gets, and how far along the edge it lies. Both halves are
 * mirrored, so the light is the same on the left and on the right.
 */
export interface Edge { at: Uint32Array; line: Float32Array; soft: Float32Array; along: Uint8Array }

export function measureEdge(width: number, height: number, scale: number): Edge {
  const across = Math.round((width + 2 * REACH) * scale);
  const down = Math.round((height + 2 * REACH) * scale);
  const straightX = width / 2 - RADIUS;
  const straightY = Math.max(0, height / 2 - RADIUS);
  const corner = (Math.PI / 2) * RADIUS;
  const way = 2 * straightX + 2 * corner + 2 * straightY;
  const at: number[] = [], line: number[] = [], soft: number[] = [], along: number[] = [];
  for (let row = 0; row < down; row++) {
    const y = (row + 0.5) / scale - REACH - height / 2;
    for (let col = 0; col < across; col++) {
      const x = Math.abs((col + 0.5) / scale - REACH - width / 2);
      const qx = x - straightX, qy = Math.abs(y) - straightY;
      // Distance to the rounded edge: positive outside, negative inside.
      const d = Math.hypot(Math.max(qx, 0), Math.max(qy, 0)) + Math.min(Math.max(qx, qy), 0) - RADIUS;
      if (d > REACH || d < -DEPTH) continue;
      const out = d > 0 ? d / REACH : -d / DEPTH;
      const glow = (d > 0 ? 1 : 0.34) * (1 - out) ** 2.4;
      const bright = Math.exp(-(((d + 0.5) / 0.85) ** 2));
      if (glow < 0.004 && bright < 0.004) continue;
      const gone = qx <= 0 ? (y < 0 ? x : way - x)
        : qy <= 0 ? straightX + corner + y + straightY
          : y < 0 ? straightX + RADIUS * Math.atan2(qx, qy) : way - straightX - RADIUS * Math.atan2(qx, qy);
      at.push(row * across + col); line.push(bright); soft.push(glow);
      along.push(Math.min(STEPS - 1, Math.max(0, Math.floor((gone / way) * STEPS))));
    }
  }
  return { at: Uint32Array.from(at), line: Float32Array.from(line), soft: Float32Array.from(soft), along: Uint8Array.from(along) };
}

const mix = (a: Rgb, b: Rgb, share: number): Rgb => [a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share, a[2] + (b[2] - a[2]) * share];

/** Thrown once; every picture starts reading it somewhere else. */
const NOISE = Float32Array.from({ length: 1 << 16 }, Math.random);

/**
 * The edge of the message box as light. `past` holds the last moments, newest
 * first: the newest stands in the middle of the top edge, and the older ones
 * have run on around the box, so every syllable travels along its outline.
 */
export function drawEdge(pixels: Uint32Array, edge: Edge, past: readonly Moment[], colours: EdgeColours): void {
  const tint = new Uint32Array(STEPS);
  const lineAt = new Float32Array(STEPS);
  const softAt = new Float32Array(STEPS);
  for (let i = 0; i < STEPS; i++) {
    const way = i / (STEPS - 1);
    const then = way * (past.length - 1);
    const newer = past[Math.floor(then)], older = past[Math.min(past.length - 1, Math.floor(then) + 1)];
    const share = then - Math.floor(then);
    const glow = (newer.glow + (older.glow - newer.glow) * share) * (1 - 0.4 * way);
    const [r, g, b] = mix(colours.person, mix(colours.agent, colours.agentEnd, way), newer.agent + (older.agent - newer.agent) * share);
    tint[i] = r | (g << 8) | (b << 16);
    lineAt[i] = 255 * Math.min(1, 2.1 * glow);
    softAt[i] = 255 * 0.95 * glow;
  }
  const { at, line, soft, along } = edge;
  let thrown = Math.floor(Math.random() * NOISE.length);
  for (let i = 0; i < at.length; i++) {
    const step = along[i];
    const alpha = Math.max(line[i] * lineAt[step], soft[i] * softAt[step]);
    // The odd fraction is thrown, or the faint light would show steps.
    // One write per pixel: every platform the app runs on stores the bytes as RGBA from the low end.
    pixels[at[i]] = tint[step] | ((alpha + NOISE[thrown++ & 0xffff]) << 24);
  }
}
