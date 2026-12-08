import { createFullscreenQuad } from "@/components/home/webglQuad";

/**
 * The WebGL half of voice mode's glow (components/home/VoiceGlow): one
 * full-surface fragment shader that paints an aurora rising from the bottom
 * edge.
 *
 * Layers, bottom to top of the maths:
 *  - a HAZE whose crest is a domain-warped noise line, tallest in the middle
 *    and sinking toward the sides; the voice lifts it;
 *  - soft vertical CURTAINS drifting upward through the haze — the shimmer;
 *  - a hot CORE hugging the bottom edge that flares with each syllable
 *    (`pulse`, the fast envelope) while the haze follows the slower `level`;
 *  - while the assistant THINKS, two comets glide along the bottom edge in
 *    opposite directions with tails that stretch with their speed, sparks
 *    rise off them, and each time they meet in the middle a pillar of light
 *    shoots up and the haze blooms — the light keeps working while nobody
 *    speaks.
 *
 * Colour is the theme's accent: deep in the haze, lifted toward white in the
 * core. On paper (light themes) the lift is smaller and the whole light
 * fainter, because there a glow reads as a tint, not a light source.
 *
 * The output is premultiplied alpha with a 1/255 dither, so the long dark
 * gradient never bands. It renders into a small backing store (the light is
 * soft, the browser's upscale costs nothing) — a few hundred thousand pixels
 * of cheap noise per frame.
 *
 * Built on raw WebGL 1 rather than three.js: one quad and one program do not
 * need a scene graph, and a WebGL 1 context exists on every GPU a WebView
 * runs on.
 */

const FRAGMENT = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
varying vec2 vUv;
uniform vec2 uRes;
uniform float uTime;
uniform float uLevel;
uniform float uPulse;
uniform float uPower;
uniform float uLight;
uniform float uSpan;
uniform float uThink;
uniform float uSweep;
uniform float uSweepVel;
uniform vec3 uColor;
uniform vec3 uSecondary;
uniform vec3 uHighlight;

float hash(vec2 p) {
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}

// Value noise over a lattice wrapped at 289 cells: still continuous (the
// wrap happens on whole lattice points), and the hash never sees a number
// large enough to lose its precision, however long a call runs.
float noise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = p - i;
  i = mod(i, 289.0);
  vec2 u = f * f * (3.0 - 2.0 * f);
  float a = hash(i);
  float b = hash(mod(i + vec2(1.0, 0.0), 289.0));
  float c = hash(mod(i + vec2(0.0, 1.0), 289.0));
  float d = hash(mod(i + vec2(1.0, 1.0), 289.0));
  return mix(mix(a, b, u.x), mix(c, d, u.x), u.y);
}

// One comet along x moving at velocity v: the same falloff on both sides
// of the head, the side behind it stretched by its speed. Every length is a
// continuous function of v, so at a turn the tail shrinks into a round
// head and regrows on the other side — it never flips over in one frame
// (a sign(v) switch did exactly that, a visible hitch at both ends).
float comet(float x, float head, float v, float base, float stretch) {
  float o = x - head;
  float len = base + stretch * max(0.0, o > 0.0 ? -v : v);
  return exp(-pow(abs(o) / len, 1.5));
}

float fbm(vec2 p) {
  float v = 0.0;
  float a = 0.5;
  for (int i = 0; i < 4; i++) {
    v += a * noise(p);
    p = p * 2.03 + vec2(1.7, 9.2);
    a *= 0.5;
  }
  return v;
}

void main() {
  vec2 uv = vUv;
  float aspect = uRes.x / max(uRes.y, 1.0);
  float x = (uv.x - 0.5) * aspect;
  float y = uv.y;
  float t = uTime;

  vec2 q = vec2(
    fbm(vec2(x * 0.9 - t * 0.11, t * 0.07)),
    fbm(vec2(x * 0.9 + 3.1 + t * 0.09, 1.7 - t * 0.05))
  );
  float crest = fbm(vec2(x * 1.1 + q.x * 1.6 - t * 0.06, q.y * 1.4 + t * 0.12));

  float dx = (uv.x - 0.5) / uSpan;
  float dome = exp(-dx * dx * 1.4);

  // Thinking: two comets mirrored about the middle, each with a tail that
  // stretches with its speed. Screen-blended, not summed, so where they
  // cross the light swells instead of blowing out.
  // The turn points stay clear of the side fade, so a head is never
  // dimmed or cut off by the edge while it slows down and turns.
  float reach = min(uSpan * 0.95, 0.34);
  float width = uSpan * 0.14;
  float h1 = 0.5 + reach * uSweep;
  float h2 = 0.5 - reach * uSweep;
  float b1 = comet(uv.x, h1, uSweepVel, width, uSpan * 0.55);
  float b2 = comet(uv.x, h2, -uSweepVel, width, uSpan * 0.55);
  float lateral = 1.0 - (1.0 - b1) * (1.0 - b2);
  float beams = lateral * uThink;
  float beam = beams * (exp(-y / 0.13) + 0.4 * exp(-y / 0.4));
  float headWidth = width * 0.6;
  float heads = (exp(-pow((uv.x - h1) / headWidth, 2.0)) + exp(-pow((uv.x - h2) / headWidth, 2.0))) * uThink;
  float hot = heads * exp(-y / 0.06);

  // Where they meet: a pillar of light shoots up through the middle and a
  // wide bloom lifts the whole haze for a moment.
  float meet = uThink * exp(-pow(uSweep / 0.22, 2.0));
  float pillar = exp(-pow((uv.x - 0.5) / (uSpan * 0.1), 2.0)) * exp(-y / (0.18 + 0.6 * meet)) * meet;
  float bloom = exp(-pow((uv.x - 0.5) / (uSpan * 0.7), 2.0)) * exp(-y / 0.45) * meet;
  float flare = pillar + 0.5 * bloom;

  // Sparks: one candidate per cell of a grid that scrolls upward; about
  // half the cells hold one, each twinkling on its own, lit only above a
  // comet or its tail and fading as it rises.
  vec2 sp = vec2(x * 16.0, y * 6.0 - t * 1.4);
  vec2 cell = mod(floor(sp), 289.0);
  vec2 f = fract(sp);
  float r = hash(cell);
  vec2 at = 0.2 + 0.6 * vec2(hash(cell + vec2(3.1, 1.7)), hash(cell + vec2(7.7, 5.3)));
  vec2 d = (f - at) / vec2(16.0, 6.0);
  float twinkle = 0.55 + 0.45 * sin(t * 7.0 + r * 40.0);
  float spark = exp(-dot(d, d) / (0.009 * 0.009)) * step(0.55, r) * twinkle;
  float sparks = spark * lateral * exp(-y / 0.38) * uThink;

  float h = (1.0 + 0.6 * beams + 0.8 * meet) * (0.34 + 0.42 * uLevel) * (0.6 + 0.8 * crest) * (0.3 + 0.7 * dome);
  float body = exp(-pow(y / max(h, 0.02), 1.35) * 1.7);

  float rays = smoothstep(0.2, 0.85, fbm(vec2(x * 2.6 + q.x * 2.2, y * 0.9 - t * 0.35)));
  float shimmer = 0.75 + 0.5 * rays;

  float core = exp(-y / (0.05 + 0.1 * uPulse)) * dome;

  float a = body * shimmer * (0.3 + 0.7 * dome) + core * (0.2 + 0.6 * uPulse)
    + beam * 0.8 + hot * 0.9 + flare * 0.9 + sparks * 1.4;
  a *= (0.3 + 0.7 * uPower) * (0.65 + 0.55 * uLevel);
  a *= smoothstep(0.0, 0.12, uv.x) * (1.0 - smoothstep(0.88, 1.0, uv.x)) * (1.0 - smoothstep(0.45, 1.0, y));

  float lift = clamp(
    core * 0.8 + beam * 0.5 + hot * 1.2 + flare + sparks * 2.0 + rays * body * 0.35,
    0.0,
    1.0
  );
  // Blend between secondary (amber/warm edge) and primary (brand gold/accent)
  // across the aurora curtains so multi-tonal brand glows stay rich and dimensional.
  float toneMix = clamp(0.35 + 0.5 * crest + 0.25 * rays, 0.0, 1.0);
  vec3 baseCol = mix(uSecondary, uColor, toneMix);
  vec3 deep = baseCol * (0.75 + 0.25 * uLight);
  vec3 bright = mix(uColor, uHighlight, 0.6 - 0.4 * uLight);
  vec3 col = mix(deep, bright, lift);

  a = a * (0.55 - 0.2 * uLight);
  a += (hash(gl_FragCoord.xy + fract(t)) - 0.5) / 255.0;
  a = clamp(a, 0.0, 1.0);
  gl_FragColor = vec4(col * a, a);
}
`;

export interface GlowFrame {
  /** Seconds of flow — accumulated by the caller, faster while someone speaks. */
  time: number;
  /** Slow voice level 0..1: how high the light stands. */
  level: number;
  /** Fast voice envelope 0..1: how hard the core flares. */
  pulse: number;
  /** 0..1: how far the thinking beams have faded in. */
  think: number;
  /** -1..1: where the thinking beams stand (mirrored about the middle). */
  sweep: number;
  /** -1..1: the beams' velocity (derivative of `sweep`), for tail and direction. */
  sweepVel: number;
  /** 0 = resting wash, 1 = call open. */
  power: number;
  /** True on a light theme. */
  light: boolean;
  /** The primary glow colour, as 0..255 channels. */
  color: readonly [number, number, number];
  /** Optional secondary curtain colour (0..255); defaults to `color`. */
  secondary?: readonly [number, number, number];
  /** Optional highlight lift colour (0..255); defaults to cool white [209, 237, 255]. */
  highlight?: readonly [number, number, number];
}

export interface GlowRenderer {
  /** Match the backing store to the element's size. Returns true when it changed. */
  resize(cssWidth: number, cssHeight: number): boolean;
  render(frame: GlowFrame): void;
  /** Delete the GPU objects. The context itself is released by the caller. */
  dispose(): void;
}

/** Half-width of the light's brightest part, in CSS pixels. */
const SPAN_PX = 520;

/**
 * Build the renderer on `canvas`, or return null where WebGL is unavailable
 * (no GPU, a blocklisted driver, the page out of contexts) — the caller then
 * paints the CSS fallback.
 */
export function createGlowRenderer(canvas: HTMLCanvasElement): GlowRenderer | null {
  const quad = createFullscreenQuad(canvas, FRAGMENT, {
    label: "voice-glow",
    resolution: 0.5,
    maxWidth: 900,
  });
  if (!quad) return null;

  const { gl } = quad;
  const uRes = quad.uniform("uRes");
  const uTime = quad.uniform("uTime");
  const uLevel = quad.uniform("uLevel");
  const uPulse = quad.uniform("uPulse");
  const uPower = quad.uniform("uPower");
  const uLight = quad.uniform("uLight");
  const uSpan = quad.uniform("uSpan");
  const uColor = quad.uniform("uColor");
  const uSecondary = quad.uniform("uSecondary");
  const uHighlight = quad.uniform("uHighlight");
  const uThink = quad.uniform("uThink");
  const uSweep = quad.uniform("uSweep");
  const uSweepVel = quad.uniform("uSweepVel");

  return {
    resize: (width, height) => quad.resize(width, height),
    render(frame) {
      if (!quad.beginFrame()) return;
      const { width, height } = quad.size();
      gl.uniform2f(uRes, width, height);
      gl.uniform1f(uTime, frame.time);
      gl.uniform1f(uLevel, frame.level);
      gl.uniform1f(uPulse, frame.pulse);
      gl.uniform1f(uPower, frame.power);
      gl.uniform1f(uThink, frame.think);
      gl.uniform1f(uSweep, frame.sweep);
      gl.uniform1f(uSweepVel, frame.sweepVel);
      gl.uniform1f(uLight, frame.light ? 1 : 0);
      gl.uniform1f(uSpan, Math.min(0.45, SPAN_PX / width));
      const sec = frame.secondary ?? frame.color;
      const hi = frame.highlight ?? [209, 237, 255];
      gl.uniform3f(uColor, frame.color[0] / 255, frame.color[1] / 255, frame.color[2] / 255);
      gl.uniform3f(uSecondary, sec[0] / 255, sec[1] / 255, sec[2] / 255);
      gl.uniform3f(uHighlight, hi[0] / 255, hi[1] / 255, hi[2] / 255);
      quad.drawFrame();
    },
    dispose: () => quad.dispose(),
  };
}
