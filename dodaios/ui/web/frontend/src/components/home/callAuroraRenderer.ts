/**
 * WebGL fluid aurora renderer for the docked voice call console
 * (components/home/CallAurora).
 *
 * Paints one continuous, liquid multi-hue light field behind the seam where
 * the call card meets the composer — glowing softly upward through the lower
 * glass of the call card, across the composer's top edge, and spilling outward
 * to the left and right wings with an atmospheric micro-dot sheen.
 *
 * Palette: cool, executive four-tone spectrum — electric sapphire, deep
 * indigo, arctic cyan, and luminous seafoam mint-teal. Voice amplitude drives
 * flow speed, crest height, wing expansion, and organic hue drift in real time.
 *
 * `dispose()` frees GPU buffers/programs; the caller releases the WebGL
 * context with `releaseWebglContext` on unmount (AP-32).
 */

const VERTEX = `
attribute vec2 aPos;
varying vec2 vUv;
void main() {
  vUv = aPos * 0.5 + 0.5;
  gl_Position = vec4(aPos, 0.0, 1.0);
}
`;

const FRAGMENT = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif

varying vec2 vUv;
uniform vec2 uRes;
uniform float uTime;
uniform float uEnergy;
uniform float uPulse;
uniform float uSpeaker;
uniform float uThink;
uniform float uSweep;
uniform float uPower;
uniform float uLight;

float hash(vec2 p) {
  p = fract(p * vec2(127.1, 311.7));
  p += dot(p, p + 34.53);
  return fract(p.x * p.y);
}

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

float fbm(vec2 p) {
  float v = 0.0;
  float a = 0.5;
  mat2 rot = mat2(0.80, -0.60, 0.60, 0.80);
  for (int i = 0; i < 4; i++) {
    v += a * noise(p);
    p = rot * p * 2.02 + vec2(1.9, 7.3);
    a *= 0.5;
  }
  return v;
}

float ellipseField(vec2 p, vec2 center, vec2 radius) {
  vec2 d = (p - center) / max(radius, vec2(0.01));
  return exp(-dot(d, d));
}

void main() {
  vec2 uv = vUv;
  float t = uTime;

  // Coordinates centered horizontally, with y=0 anchored at the call/composer seam.
  float seamY = 0.27;
  vec2 p = vec2((uv.x - 0.5) * 2.0, (uv.y - seamY) * 1.45);

  // Two-stage domain warp for genuinely fluid, silky aurora currents.
  vec2 q = vec2(
    fbm(vec2(p.x * 1.15 - t * 0.22, p.y * 1.35 + t * 0.14)),
    fbm(vec2(p.x * 1.10 + 4.2 + t * 0.17, p.y * 1.25 - t * 0.19))
  );
  vec2 r = vec2(
    fbm(vec2(p.x * 1.55 + q.x * 1.7 + t * 0.15, p.y * 1.45 + q.y * 1.3 - t * 0.18)),
    fbm(vec2(p.x * 1.40 - q.y * 1.5 - t * 0.13, p.y * 1.50 + q.x * 1.4 + t * 0.12))
  );

  float flow = fbm(p * 1.35 + r * 1.55 + vec2(t * 0.08, -t * 0.16));
  float energy = clamp(uEnergy, 0.0, 1.0);
  float pulse = clamp(uPulse, 0.0, 1.0);
  float think = clamp(uThink, 0.0, 1.0);

  // Warp the sampling space slightly with speech energy so lobes billow organically.
  vec2 wp = p + (q - 0.5) * (0.28 + 0.24 * energy) + (r - 0.5) * (0.14 + 0.18 * pulse);

  // Four-tone cool executive spectrum:
  //   sapphire (cobalt anchor), indigo (deep cool flank),
  //   arctic cyan (syllable crest), seafoam mint-teal (organic assistant bloom).
  vec3 cSapphire = mix(vec3(0.24, 0.51, 0.96), vec3(0.14, 0.40, 0.88), uLight);
  vec3 cIndigo   = mix(vec3(0.41, 0.44, 0.95), vec3(0.32, 0.34, 0.84), uLight);
  vec3 cCyan     = mix(vec3(0.22, 0.75, 0.97), vec3(0.06, 0.58, 0.84), uLight);
  vec3 cMint     = mix(vec3(0.25, 0.84, 0.72), vec3(0.08, 0.64, 0.55), uLight);
  vec3 cIce      = vec3(0.84, 0.95, 1.00);

  // Horizontal drift modulated by live voice state and subtle thinking sweep.
  float spread = 1.0 + 0.22 * energy;
  float lift = 0.04 + 0.14 * energy + 0.06 * pulse;
  float assistantBias = smoothstep(-0.8, 0.8, uSpeaker);

  // Lobe 1: Deep Sapphire core gliding around center-left of the seam.
  vec2 c1 = vec2(-0.22 + 0.24 * sin(t * 0.38) + 0.14 * uSweep * think, lift * 0.55);
  float f1 = ellipseField(wp, c1, vec2(0.56 * spread, 0.34 + 0.22 * energy));

  // Lobe 2: Indigo-violet wing spilling gracefully off the left flank.
  vec2 c2 = vec2(-0.56 + 0.18 * cos(t * 0.29), 0.06 + 0.10 * energy);
  float f2 = ellipseField(wp, c2, vec2(0.46 * spread, 0.30 + 0.16 * energy));

  // Lobe 3: Seafoam mint-teal bloom gliding into the right wing & across the seam.
  float mintPhase = sin(t * 0.26 + 0.6) * 0.32 + 0.26 * assistantBias;
  vec2 c3 = vec2(0.34 + mintPhase - 0.18 * uSweep * think, 0.05 + 0.12 * energy);
  float f3 = ellipseField(wp, c3, vec2(0.50 * spread, 0.32 + 0.20 * energy));

  // Lobe 4: Fast arctic-cyan liquid ribbon surging along the seam on every syllable.
  vec2 c4 = vec2(0.38 * sin(t * 0.62) + 0.36 * uSweep * think, lift * 0.95);
  float f4 = ellipseField(wp, c4, vec2(0.42 + 0.22 * pulse, 0.20 + 0.22 * energy + 0.14 * pulse));

  // Rising silky vertical curtains above the seam (visible inside the frosted call card).
  float aboveSeam = smoothstep(-0.18, 0.08, p.y);
  float curtainWave = smoothstep(0.24, 0.82, fbm(vec2(p.x * 2.4 + q.x * 1.9, p.y * 0.85 - t * 0.42)));
  float curtainFade = exp(-max(p.y, 0.0) / (0.28 + 0.42 * energy + 0.18 * pulse));
  float centerEnvelope = exp(-p.x * p.x * 1.35);
  float curtains = aboveSeam * curtainWave * curtainFade * centerEnvelope * (0.35 + 0.85 * energy + 0.55 * pulse);

  // Crisp luminous seam ribbon hugging the top edge of the composer.
  float seamLine = exp(-pow(p.y / (0.08 + 0.06 * pulse), 2.0)) * exp(-p.x * p.x * 0.95);
  float seamShimmer = 0.65 + 0.35 * sin(p.x * 3.8 - t * 1.6 + q.x * 4.0);
  float seamGlow = seamLine * seamShimmer * (0.28 + 0.55 * energy + 0.60 * pulse + 0.35 * think);

  // Thinking wave: smooth luminous sweep traveling smoothly back and forth.
  float thinkHead = 0.58 * uSweep;
  float thinkWave = exp(-pow((p.x - thinkHead) / 0.32, 2.0)) * exp(-pow(p.y / 0.18, 2.0)) * think;

  // Weight colors organically — assistant speech shifts more luminous mint-teal,
  // user speech stays crisp sapphire-indigo-cyan.
  float mintWeight = mix(0.45, 1.05, assistantBias) * (0.72 + 0.45 * flow);
  float indigoWeight = mix(0.95, 0.58, assistantBias);

  vec3 accum =
      cSapphire * f1 * (0.85 + 0.40 * flow)
    + cIndigo   * f2 * indigoWeight
    + cMint     * f3 * mintWeight
    + cCyan     * f4 * (0.65 + 0.75 * pulse)
    + mix(cSapphire, mix(cCyan, cMint, 0.45 * assistantBias), flow) * curtains * 0.85
    + mix(cCyan, cIce, 0.42 * (1.0 - uLight)) * seamGlow
    + mix(cCyan, cMint, 0.5 + 0.5 * uSweep) * thinkWave * 0.85;

  float field =
      f1 * 0.56
    + f2 * 0.44
    + f3 * (0.42 + 0.18 * assistantBias)
    + f4 * (0.36 + 0.34 * pulse)
    + curtains * 0.55
    + seamGlow * 0.72
    + thinkWave * 0.52;

  // Normalize color safely so overlapping lobes stay pure and luminous, never muddy.
  vec3 col = accum / max(field + 0.18, 0.18);
  float hotLift = clamp(seamGlow * 0.55 + pulse * f4 * 0.48 + thinkWave * 0.42, 0.0, 0.72);
  col = mix(col, cIce, hotLift * (1.0 - 0.65 * uLight));

  // Subtle studio micro-dot sheen emerging only in the outer glowing wings.
  vec2 dotCell = fract(gl_FragCoord.xy / 6.0) - 0.5;
  float dotPoint = exp(-dot(dotCell, dotCell) * 26.0);
  float wingMask = smoothstep(0.46, 0.86, abs(p.x)) * (1.0 - smoothstep(0.88, 1.0, abs(p.x)));
  float dotSheen = dotPoint * wingMask * clamp(field, 0.0, 1.0) * (0.14 - 0.08 * uLight);

  // Smooth fade to zero before all four canvas boundaries so no box edge ever appears.
  float edgeX = smoothstep(0.0, 0.14, uv.x) * (1.0 - smoothstep(0.86, 1.0, uv.x));
  float edgeY = smoothstep(0.0, 0.16, uv.y) * (1.0 - smoothstep(0.76, 1.0, uv.y));
  float mask = edgeX * edgeY;

  float intensity = (0.42 + 0.58 * energy + 0.26 * pulse + 0.22 * think) * uPower;
  float alpha = clamp((field * intensity + dotSheen) * mask * (0.64 - 0.24 * uLight), 0.0, 0.92);

  // 1/255 dither prevents smooth dark gradients from banding.
  alpha = clamp(alpha + (hash(gl_FragCoord.xy + fract(t)) - 0.5) / 255.0, 0.0, 1.0);
  gl_FragColor = vec4(col * alpha, alpha);
}
`;

export interface AuroraFrame {
  time: number;
  energy: number;
  pulse: number;
  /** -1 = user speaking, +1 = assistant speaking, 0 = neutral. */
  speaker: number;
  think: number;
  sweep: number;
  power: number;
  light: boolean;
}

export interface AuroraRenderer {
  resize(cssWidth: number, cssHeight: number): boolean;
  render(frame: AuroraFrame): void;
  dispose(): void;
}

const RESOLUTION = 0.6;
const MAX_WIDTH = 1024;

function compile(gl: WebGLRenderingContext, type: number, source: string): WebGLShader | null {
  const shader = gl.createShader(type);
  if (!shader) return null;
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS) && !gl.isContextLost()) {
    console.warn("[call-aurora] shader failed to compile:", gl.getShaderInfoLog(shader));
    gl.deleteShader(shader);
    return null;
  }
  return shader;
}

/**
 * Create the WebGL aurora renderer on `canvas`, or return null where WebGL is
 * unavailable so `CallAurora` falls back to its CSS liquid blobs.
 *
 * The caller owns the context and hands it back via `releaseWebglContext`
 * after unmount (AP-32).
 */
export function createCallAuroraRenderer(canvas: HTMLCanvasElement): AuroraRenderer | null {
  let gl: WebGLRenderingContext | null = null;
  try {
    gl = canvas.getContext("webgl", {
      alpha: true,
      premultipliedAlpha: true,
      antialias: false,
      depth: false,
      stencil: false,
      preserveDrawingBuffer: false,
      powerPreference: "low-power",
    });
  } catch (err) {
    console.warn("[call-aurora] WebGL context unavailable:", err);
    return null;
  }
  if (!gl || gl.isContextLost()) return null;

  const vs = compile(gl, gl.VERTEX_SHADER, VERTEX);
  const fs = compile(gl, gl.FRAGMENT_SHADER, FRAGMENT);
  const program = gl.createProgram();
  if (!vs || !fs || !program) return null;
  gl.attachShader(program, vs);
  gl.attachShader(program, fs);
  gl.linkProgram(program);
  gl.deleteShader(vs);
  gl.deleteShader(fs);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    if (!gl.isContextLost()) {
      console.warn("[call-aurora] shader program failed to link:", gl.getProgramInfoLog(program));
    }
    gl.deleteProgram(program);
    return null;
  }

  const buffer = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  const aPos = gl.getAttribLocation(program, "aPos");

  const ctx = gl;
  const u = (name: string) => ctx.getUniformLocation(program, name);
  const uRes = u("uRes");
  const uTime = u("uTime");
  const uEnergy = u("uEnergy");
  const uPulse = u("uPulse");
  const uSpeaker = u("uSpeaker");
  const uThink = u("uThink");
  const uSweep = u("uSweep");
  const uPower = u("uPower");
  const uLight = u("uLight");

  let cssWidth = 1;
  let cssHeight = 1;

  return {
    resize(width, height) {
      const scale = Math.min(RESOLUTION, MAX_WIDTH / Math.max(width, 1));
      const w = Math.max(1, Math.round(width * scale));
      const h = Math.max(1, Math.round(height * scale));
      cssWidth = Math.max(width, 1);
      cssHeight = Math.max(height, 1);
      if (canvas.width === w && canvas.height === h) return false;
      canvas.width = w;
      canvas.height = h;
      return true;
    },
    render(frame) {
      if (!gl || gl.isContextLost()) return;
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.useProgram(program);
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      gl.enableVertexAttribArray(aPos);
      gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 0, 0);
      gl.uniform2f(uRes, cssWidth, cssHeight);
      gl.uniform1f(uTime, frame.time);
      gl.uniform1f(uEnergy, frame.energy);
      gl.uniform1f(uPulse, frame.pulse);
      gl.uniform1f(uSpeaker, frame.speaker);
      gl.uniform1f(uThink, frame.think);
      gl.uniform1f(uSweep, frame.sweep);
      gl.uniform1f(uPower, frame.power);
      gl.uniform1f(uLight, frame.light ? 1 : 0);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    },
    dispose() {
      if (!gl || gl.isContextLost()) return;
      gl.deleteBuffer(buffer);
      gl.deleteProgram(program);
    },
  };
}
