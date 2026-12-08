import * as THREE from 'three';

export interface MoltenEdgeOptions {
  heat?: number;
  baseColor?: THREE.ColorRepresentation;
  moltenLow?: THREE.ColorRepresentation;
  moltenHigh?: THREE.ColorRepresentation;
  emissiveBoost?: number;
  coreHeat?: number;
  minY?: number;
  maxY?: number;
}

export interface FilmstripShaderOptions {
  frameCount?: number;
  scrollSpeed?: number;
  flapSpeed?: number;
  borderGlow?: number;
}

export interface WaterfallShaderOptions {
  flowSpeed?: number;
  opacity?: number;
  deepColor?: THREE.ColorRepresentation;
  midColor?: THREE.ColorRepresentation;
  brightColor?: THREE.ColorRepresentation;
  foamColor?: THREE.ColorRepresentation;
}

export interface GlassChartShaderOptions {
  opacity?: number;
  glowStrength?: number;
  deepColor?: THREE.ColorRepresentation;
  bodyColor?: THREE.ColorRepresentation;
  rimColor?: THREE.ColorRepresentation;
  sledReflectColor?: THREE.ColorRepresentation;
}

const SHARED_NOISE = /* glsl */ `
float hash21(vec2 p) {
  p = fract(p * vec2(127.1, 311.7));
  p += dot(p, p + 34.53);
  return fract(p.x * p.y);
}
float vNoise(vec2 p) {
  vec2 i = floor(p), f = fract(p), u = f * f * (3.0 - 2.0 * f);
  return mix(
    mix(hash21(i), hash21(i + vec2(1.0, 0.0)), u.x),
    mix(hash21(i + vec2(0.0, 1.0)), hash21(i + vec2(1.0, 1.0)), u.x),
    u.y
  );
}
float fbm2(vec2 p) { return vNoise(p) * 0.65 + vNoise(p * 2.13 + vec2(13.7, 7.9)) * 0.35; }
`;

const WORLD_POS_VERT = /* glsl */ `
varying vec2 vUv;
varying vec3 vNormalWorld;
varying vec3 vViewDir;
varying vec3 vLocalPos;
void main() {
  vUv = uv;
  vLocalPos = position;
  mat4 worldMat = modelMatrix;
  #ifdef USE_INSTANCING
    worldMat = modelMatrix * instanceMatrix;
  #endif
  vec4 wp = worldMat * vec4(position, 1.0);
  vec3 instScale = vec3(
    max(length(worldMat[0].xyz), 1e-4),
    max(length(worldMat[1].xyz), 1e-4),
    max(length(worldMat[2].xyz), 1e-4)
  );
  vNormalWorld = normalize(mat3(worldMat) * (normal / instScale));
  vViewDir = normalize(cameraPosition - wp.xyz);
  gl_Position = projectionMatrix * viewMatrix * wp;
}
`;

const UV_ONLY_VERT = /* glsl */ `
varying vec2 vUv;
void main() {
  vUv = uv;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}
`;

// 1. Molten Forged-Metal Edge Glow Shader (W01 '{' braces & W05 copper rods)
const MOLTEN_EDGE_FRAG = /* glsl */ `
uniform float uTime, uHeat, uEmissiveBoost, uCoreHeat, uMinY, uMaxY;
uniform vec3 uBaseColor, uMoltenLow, uMoltenHigh;
varying vec3 vNormalWorld, vViewDir, vLocalPos;
varying vec2 vUv;
${SHARED_NOISE}
void main() {
  vec3 Ngeom = normalize(vNormalWorld + vec3(1e-5));
  vec3 V = normalize(vViewDir + vec3(1e-5));
  vec3 L = normalize(vec3(0.32, 0.88, 0.38));

  // Dark sand-cast pitted iron flat face relief (coarse slag pits + fine forge grain)
  float pitCoarse = fbm2(vLocalPos.xy * 7.5 + vLocalPos.zy * 6.2);
  float pitFine = vNoise(vLocalPos.xy * 28.0 + vLocalPos.zy * 24.0);
  float grain = pitCoarse * 0.62 + pitFine * 0.38;
  vec3 Npit = normalize(Ngeom + vec3(pitFine - 0.5, pitCoarse - 0.5, (pitFine - pitCoarse) * 0.7) * 0.24);

  float coolKey = max(dot(Npit, L), 0.0);
  float warmUp = max(dot(Npit, vec3(0.0, -1.0, 0.0)), 0.0);
  float spec = pow(max(dot(Npit, normalize(L + V)), 0.0), 24.0) * (0.28 + 0.58 * grain);
  float pitShade = 0.58 + 0.64 * grain;
  vec3 metalCore = uBaseColor * pitShade * (0.56 + 1.08 * coolKey)
    + vec3(0.20, 0.24, 0.30) * spec * 0.54
    + vec3(0.42, 0.14, 0.03) * warmUp * 0.18;

  // Strictly grazing beveled outer edges + hottest lower dripping tip glow molten orange-gold
  float fresnel = pow(max(0.0, 1.0 - abs(dot(Ngeom, V))), 2.2);
  float rimMask = smoothstep(0.24, 0.78, fresnel);
  float yNorm = clamp((vLocalPos.y - uMinY) / max(uMaxY - uMinY, 1e-4), 0.0, 1.0);
  float lowerTip = pow(1.0 - smoothstep(0.0, 0.20, yNorm), 1.75);
  float edgeGlow = clamp(rimMask * (0.86 + 0.32 * (1.0 - yNorm)) + lowerTip * 0.96 + uCoreHeat, 0.0, 1.0);
  float pulse = 0.95 + 0.05 * sin(uTime * 1.9 + pitCoarse * 5.0);
  float heatMask = smoothstep(0.18, 0.94, edgeGlow) * clamp(uHeat, 0.0, 1.0);

  vec3 moltenCol = mix(uMoltenLow, uMoltenHigh, smoothstep(0.26, 0.86, heatMask));
  vec3 emissive = moltenCol * pow(max(heatMask, 0.0), 1.2) * uEmissiveBoost * pulse;
  gl_FragColor = vec4(metalCore + emissive, 1.0);
}
`;

// 2. Backlit Celluloid Filmstrip Shader (W07 — 4 sequential flapping ivory bird frames)
const FILMSTRIP_FRAG = /* glsl */ `
uniform float uTime, uFrameCount, uScrollSpeed, uFlapSpeed, uBorderGlow;
varying vec2 vUv;
${SHARED_NOISE}
float sdBox(vec2 p, vec2 b) {
  vec2 d = abs(p) - b;
  return length(max(d, 0.0)) + min(max(d.x, d.y), 0.0);
}
float sdSeg(vec2 p, vec2 a, vec2 b) {
  vec2 pa = p - a, ba = b - a;
  return length(pa - ba * clamp(dot(pa, ba) / max(dot(ba, ba), 1e-5), 0.0, 1.0));
}
vec2 rot2(vec2 p, float a) {
  float c = cos(a), s = sin(a);
  return vec2(c * p.x - s * p.y, s * p.x + c * p.y);
}
vec2 evalWing(vec2 p, vec2 pivot, float angle, float len, float span) {
  vec2 q = rot2(p - pivot, -angle);
  float radial = length(q), fanPos = (atan(q.y, q.x) + 1.12) / 1.24;
  float notch = 0.055 * smoothstep(0.0, 0.35, fanPos) * pow(abs(sin(fanPos * 18.8495)), 0.7);
  float edgeLen = len * (0.42 + 0.58 * sin(clamp(fanPos, 0.0, 1.0) * 3.14159)) - notch;
  float inFan = smoothstep(-0.04, 0.04, fanPos) * smoothstep(1.04, 0.94, fanPos);
  float body = smoothstep(edgeLen + 0.014, edgeLen - 0.014, radial) * smoothstep(0.01, 0.05, radial) * inFan;
  float spar = smoothstep(span, span * 0.45, sdSeg(q, vec2(0.0), vec2(len * 0.92, 0.03)));
  float groove = abs(sin(fanPos * 18.8495)) * smoothstep(0.07, len * 0.85, radial);
  return vec2(max(body, spar), groove);
}
vec3 renderBirdFrame(vec2 fUv, float frameIdx) {
  // Deep cerulean sky (#1a52a4 top -> #4e96de horizon) & warm sunlit cream cumulus clouds
  vec3 skyHorizon = vec3(0.306, 0.588, 0.871);
  vec3 skyMid = vec3(0.165, 0.415, 0.745);
  vec3 skyTop = vec3(0.102, 0.322, 0.643);
  vec3 col = mix(skyHorizon, skyMid, smoothstep(0.06, 0.48, fUv.y));
  col = mix(col, skyTop, smoothstep(0.42, 0.96, fUv.y));
  float cn = fbm2(vec2(fUv.x * 4.4 + frameIdx * 0.55, fUv.y * 3.6));
  float cnHi = fbm2(vec2(fUv.x * 8.2 + frameIdx * 1.1, fUv.y * 6.4));
  float cMask = smoothstep(0.36, 0.03, fUv.y - (cn - 0.44) * 0.46);
  vec3 cloudShade = vec3(0.34, 0.44, 0.62);
  vec3 cloudCream = vec3(0.95, 0.88, 0.74);
  vec3 cCol = mix(cloudShade, cloudCream, smoothstep(0.28, 0.72, cn * 0.65 + cnHi * 0.35 + fUv.y * 0.4));
  col = mix(col, cCol, cMask * 0.86);

  // Sequential flapping phase across the 4 frames (100% frozen when uTime stops)
  float phase = frameIdx * 1.45 + uTime * uFlapSpeed * 3.6;
  float flap = sin(phase), lift = cos(phase);
  vec2 p = rot2(vec2((fUv.x - 0.50) * 1.24, (fUv.y - 0.48) * 1.06 - lift * 0.038), -0.14 - flap * 0.05);
  vec3 ivoryLit = vec3(0.95, 0.90, 0.80), ivoryShade = vec3(0.42, 0.38, 0.33);
  vec3 brass = vec3(0.74, 0.49, 0.18), seamCol = vec3(0.11, 0.08, 0.06);

  // Far wing + fanned mechanical tail with crisp charcoal-bronze feather outlines
  vec2 farW = evalWing(p, vec2(-0.02, 0.05), 1.25 + flap * 0.72, 0.36, 0.024);
  float farEdge = smoothstep(0.02, 0.34, farW.x) * (1.0 - smoothstep(0.68, 0.96, farW.x));
  vec3 farCol = mix(ivoryShade * 0.82, ivoryLit * 0.84, pow(clamp(farW.y, 0.0, 1.0), 0.7));
  farCol = mix(farCol, seamCol, clamp((1.0 - smoothstep(0.06, 0.28, farW.y)) * 0.62 + farEdge * 0.55, 0.0, 1.0));
  col = mix(col, farCol, farW.x);

  vec2 tailW = evalWing(p, vec2(-0.18, -0.02), -2.55 + flap * 0.08, 0.24, 0.017);
  vec3 tailCol = mix(ivoryShade * 0.85, ivoryLit * 0.92, pow(clamp(tailW.y, 0.0, 1.0), 0.75));
  tailCol = mix(tailCol, seamCol, (1.0 - smoothstep(0.08, 0.28, tailW.y)) * 0.58);
  col = mix(col, tailCol, tailW.x);

  // Sculpted ivory torso, head, crisp charcoal-bronze panel seams, brass beak & eye
  float torsoD = sdSeg(p, vec2(-0.19, -0.03), vec2(0.14, 0.04)) - 0.074;
  float chestD = length((p - vec2(0.03, 0.01)) * vec2(0.85, 1.25)) - 0.097;
  float bodyD = min(min(torsoD, chestD), length(p - vec2(0.24, 0.085)) - 0.058);
  vec3 bodyCol = mix(ivoryShade, ivoryLit, clamp(0.46 + (p.y - 0.01) * 4.2 + p.x * 0.95, 0.0, 1.0));
  float panelLine = smoothstep(0.012, 0.003, abs(sin((p.x + p.y * 0.3) * 42.0) * 0.022));
  float bodyOutline = smoothstep(0.018, 0.002, abs(bodyD));
  bodyCol = mix(bodyCol, seamCol, clamp(panelLine * 0.58 + bodyOutline * 0.75, 0.0, 1.0));
  col = mix(col, bodyCol, smoothstep(0.012, -0.010, bodyD));
  float beakR = mix(0.025, 0.005, clamp((p.x - 0.285) / 0.08, 0.0, 1.0));
  col = mix(col, brass * 1.12, smoothstep(0.008, -0.006, sdSeg(p, vec2(0.285, 0.085), vec2(0.368, 0.072)) - beakR));
  col = mix(col, brass, smoothstep(0.019, 0.011, length(p - vec2(0.255, 0.095))));
  col = mix(col, seamCol, smoothstep(0.010, 0.005, length(p - vec2(0.257, 0.096))));

  // Foreground articulated near wing + deeply shaded feather grooves & brass shoulder pivot
  vec2 nearW = evalWing(p, vec2(0.02, 0.02), 0.25 + flap * 1.08, 0.40, 0.026);
  float nearEdge = smoothstep(0.02, 0.36, nearW.x) * (1.0 - smoothstep(0.68, 0.96, nearW.x));
  vec3 nearCol = mix(ivoryShade * 0.92, ivoryLit * 1.02, pow(clamp(nearW.y, 0.0, 1.0), 0.65));
  nearCol = mix(nearCol, seamCol, clamp((1.0 - smoothstep(0.06, 0.30, nearW.y)) * 0.68 + nearEdge * 0.6, 0.0, 1.0));
  col = mix(col, nearCol, nearW.x);
  float jointD = length(p - vec2(0.02, 0.02));
  col = mix(col, seamCol, smoothstep(0.044, 0.036, jointD));
  col = mix(col, brass * 1.15, smoothstep(0.036, 0.026, jointD));
  return mix(col, seamCol, smoothstep(0.016, 0.010, jointD));
}
vec3 srgbToLinear(vec3 c) {
  return pow(max(c, vec3(0.0)), vec3(2.2));
}
void main() {
  float scrollU = vUv.x * uFrameCount - uTime * uScrollSpeed;
  float frameIdx = floor(scrollU), localU = fract(scrollU), v = vUv.y;
  float projGlow = 0.88 + 0.44 * exp(-vUv.x * 2.1);
  float cellGrain = fbm2(vec2(scrollU * 14.0, v * 28.0));
  float edgeBands = 0.48 + 0.52 * sin(v * 3.14159);
  vec3 amberDeep = vec3(0.50, 0.17, 0.03);
  vec3 amberLit = vec3(0.95, 0.50, 0.10);
  vec3 amberSrgb = mix(amberDeep, amberLit, clamp(edgeBands * (0.72 + 0.40 * cellGrain), 0.0, 1.0));
  vec3 amberLin = srgbToLinear(amberSrgb) * uBorderGlow * projGlow;

  if (v < 0.165 || v > 0.835) {
    float sx = fract(scrollU * 6.0) - 0.5;
    float sy = (v < 0.5) ? (v - 0.082) : (v - 0.918);
    float holeD = sdBox(vec2(sx, sy * 6.4), vec2(0.25, 0.24));
    float holeMask = smoothstep(-0.04, 0.03, holeD);
    float rimShade = smoothstep(0.0, 0.14, holeD);
    vec3 marginCol = amberLin * (0.72 + 0.28 * rimShade);
    gl_FragColor = vec4(mix(vec3(0.008, 0.003, 0.002), marginCol, holeMask), 1.0);
    return;
  }
  if (localU < 0.042 || localU > 0.958) {
    gl_FragColor = vec4(amberLin * (0.74 + 0.22 * cellGrain), 1.0);
    return;
  }
  vec2 fUv = vec2((localU - 0.042) / 0.916, (v - 0.165) / 0.67);
  vec3 frameSrgb = renderBirdFrame(fUv, frameIdx);
  float scratch = smoothstep(0.96, 1.0, vNoise(vec2(vUv.x * 95.0, floor(uTime * 12.0) * 0.17 + vUv.y * 2.5)));
  float edgeDist = min(min(fUv.x, 1.0 - fUv.x), min(fUv.y, 1.0 - fUv.y));
  frameSrgb = mix(frameSrgb, vec3(0.78, 0.38, 0.09), (1.0 - smoothstep(0.0, 0.12, edgeDist)) * 0.44);
  frameSrgb += vec3(0.16, 0.12, 0.06) * scratch * 0.30;
  vec3 frameLin = srgbToLinear(frameSrgb) * (0.88 + 0.28 * projGlow);
  gl_FragColor = vec4(frameLin, 1.0);
}
`;

// 3. Glowing Turquoise Waterfall Gorge Shader (W09)
const WATERFALL_FRAG = /* glsl */ `
uniform float uTime, uFlowSpeed, uOpacity;
uniform vec3 uDeepColor, uMidColor, uBrightColor, uFoamColor;
varying vec2 vUv;
${SHARED_NOISE}
void main() {
  float flow = uTime * uFlowSpeed;
  vec2 flowUv = vec2(vUv.x * 5.0, vUv.y * 8.0 + flow * 2.4);
  float n1 = fbm2(flowUv), n2 = fbm2(flowUv * 1.9 + vec2(n1 * 1.2, flow * 1.4));
  float streak = sin(vUv.x * 26.0 + n1 * 4.5) * 0.5 + 0.5;
  vec3 col = mix(uDeepColor, uMidColor, smoothstep(0.22, 0.85, n1 * 0.55 + n2 * 0.45));
  col = mix(col, uBrightColor, smoothstep(0.45, 0.92, n2 * 0.65 + streak * 0.35));

  float ledgeWave = sin(vUv.y * 16.0 + flow * 3.2 + n1 * 2.6) * 0.5 + 0.5;
  float edgeBank = 1.0 - smoothstep(0.0, 0.18, min(vUv.x, 1.0 - vUv.x));
  float crest = smoothstep(0.72, 0.94, ledgeWave * n2 + edgeBank * 0.55);
  float foam = clamp(crest + smoothstep(0.16, 0.0, vUv.y) * (0.65 + 0.35 * n1) * 0.85, 0.0, 1.0);
  col = mix(col, uFoamColor * 1.18, foam);
  gl_FragColor = vec4(col, clamp(uOpacity * (0.82 + 0.18 * foam), 0.0, 0.98));
}
`;

// 4. Emerald-Teal Blown-Glass Bar Chart Prism Shader (W04)
const GLASS_CHART_FRAG = /* glsl */ `
uniform float uTime, uOpacity, uGlowStrength;
uniform vec3 uDeepColor, uBodyColor, uRimColor, uSledReflectColor;
varying vec2 vUv;
varying vec3 vNormalWorld, vViewDir, vLocalPos;
${SHARED_NOISE}
void main() {
  vec3 N = normalize(vNormalWorld + vec3(1e-5));
  vec3 V = normalize(vViewDir + vec3(1e-5));
  float hNorm = clamp(vLocalPos.y + 0.5, 0.0, 1.0);
  float sideMask = 1.0 - smoothstep(0.60, 0.90, abs(N.y));
  float topMask = smoothstep(0.65, 0.95, N.y);

  // Deep translucent blown-emerald core with subtle vertical depth attenuation
  vec3 col = mix(uDeepColor, uBodyColor, 0.20 + 0.38 * smoothstep(0.08, 0.92, hNorm));

  // Sharp vertical internal glass flute refraction highlights + fine trapped air bubbles
  float viewShift = dot(V, vec3(0.75, 0.0, -0.66));
  float fluteA = pow(0.5 + 0.5 * sin(vUv.x * 25.1327 + viewShift * 4.2 + vLocalPos.z * 5.0), 5.5);
  float fluteB = pow(0.5 + 0.5 * sin(vUv.x * 43.9822 - viewShift * 3.1 + 1.4), 7.0);
  float bubble = smoothstep(0.82, 0.97, vNoise(vec2(vUv.x * 18.0, hNorm * 22.0 - uTime * 0.12)));
  col += uRimColor * sideMask * (fluteA * 0.36 + fluteB * 0.22 + bubble * 0.16);

  // Intense crystalline aqua Fresnel rim + sharp prism corner bevel edges
  float fresnel = pow(max(0.0, 1.0 - abs(dot(N, V))), 2.25);
  float edgeU = smoothstep(0.37, 0.495, abs(vUv.x - 0.5));
  float topLip = smoothstep(0.91, 0.995, hNorm);
  float cornerRim = clamp(edgeU * sideMask * 0.74 + topLip * 0.64, 0.0, 1.0);
  col += uRimColor * (fresnel * 1.08 + cornerRim * 0.70) * uGlowStrength;

  // Bright glazed top cap specular highlight
  vec3 Lkey = normalize(vec3(0.35, 0.90, 0.32));
  float spec = pow(max(dot(N, normalize(Lkey + V)), 0.0), 52.0);
  float topGlaze = topMask * (0.36 + 0.64 * pow(max(dot(N, normalize(vec3(0.25, 0.85, 0.45) + V)), 0.0), 14.0));
  col += mix(uRimColor, vec3(0.92, 1.0, 0.99), 0.55) * (spec * 1.15 + topGlaze * 0.62);

  // Warm molten-amber reflection tint near the iron sled base (hNorm < 0.25)
  float baseReflect = smoothstep(0.25, 0.0, hNorm);
  col = mix(col, uSledReflectColor * 0.88, baseReflect * (0.38 + 0.36 * fresnel));
  col += uSledReflectColor * baseReflect * sideMask * 0.24;

  float alpha = clamp(
    uOpacity * (0.64 + 0.24 * hNorm) + fresnel * 0.32 + cornerRim * 0.24 + spec * 0.26 + topMask * 0.16,
    0.42,
    0.95
  );
  gl_FragColor = vec4(col, alpha);
}
`;

export function createMoltenEdgeMaterial(options: MoltenEdgeOptions = {}): THREE.ShaderMaterial {
  return new THREE.ShaderMaterial({
    name: 'FactoryMoltenEdgeShader',
    side: THREE.FrontSide,
    depthWrite: true,
    fog: false,
    toneMapped: false,
    uniforms: {
      uTime: { value: 0 },
      uHeat: { value: options.heat ?? 0.9 },
      uEmissiveBoost: { value: options.emissiveBoost ?? 1.75 },
      uCoreHeat: { value: options.coreHeat ?? 0.0 },
      uMinY: { value: options.minY ?? -0.8 },
      uMaxY: { value: options.maxY ?? 1.4 },
      uBaseColor: { value: new THREE.Color(options.baseColor ?? '#242326') },
      uMoltenLow: { value: new THREE.Color(options.moltenLow ?? '#ff5a0e') },
      uMoltenHigh: { value: new THREE.Color(options.moltenHigh ?? '#ffc83a') },
    },
    vertexShader: WORLD_POS_VERT,
    fragmentShader: MOLTEN_EDGE_FRAG,
  });
}

export function createFilmstripShaderMaterial(
  options: FilmstripShaderOptions = {},
): THREE.ShaderMaterial {
  return new THREE.ShaderMaterial({
    name: 'FactoryFilmstripShader',
    side: THREE.DoubleSide,
    transparent: false,
    depthWrite: true,
    fog: false,
    toneMapped: false,
    uniforms: {
      uTime: { value: 0 },
      uFrameCount: { value: options.frameCount ?? 4.0 },
      uScrollSpeed: { value: options.scrollSpeed ?? 0.14 },
      uFlapSpeed: { value: options.flapSpeed ?? 0.38 },
      uBorderGlow: { value: options.borderGlow ?? 1.18 },
    },
    vertexShader: UV_ONLY_VERT,
    fragmentShader: FILMSTRIP_FRAG,
  });
}

export function createWaterfallShaderMaterial(
  options: WaterfallShaderOptions = {},
): THREE.ShaderMaterial {
  return new THREE.ShaderMaterial({
    name: 'FactoryWaterfallShader',
    side: THREE.DoubleSide,
    transparent: true,
    depthWrite: false,
    fog: false,
    toneMapped: false,
    uniforms: {
      uTime: { value: 0 },
      uFlowSpeed: { value: options.flowSpeed ?? 0.72 },
      uOpacity: { value: options.opacity ?? 0.9 },
      uDeepColor: { value: new THREE.Color(options.deepColor ?? '#0d6e73') },
      uMidColor: { value: new THREE.Color(options.midColor ?? '#1aa89e') },
      uBrightColor: { value: new THREE.Color(options.brightColor ?? '#68fff0') },
      uFoamColor: { value: new THREE.Color(options.foamColor ?? '#ebfffd') },
    },
    vertexShader: UV_ONLY_VERT,
    fragmentShader: WATERFALL_FRAG,
  });
}

export function createGlassChartShaderMaterial(
  options: GlassChartShaderOptions = {},
): THREE.ShaderMaterial {
  return new THREE.ShaderMaterial({
    name: 'FactoryGlassChartShader',
    side: THREE.FrontSide,
    transparent: true,
    depthWrite: false,
    fog: false,
    toneMapped: false,
    uniforms: {
      uTime: { value: 0 },
      uOpacity: { value: options.opacity ?? 0.62 },
      uGlowStrength: { value: options.glowStrength ?? 1.15 },
      uDeepColor: { value: new THREE.Color(options.deepColor ?? '#094542') },
      uBodyColor: { value: new THREE.Color(options.bodyColor ?? '#127a74') },
      uRimColor: { value: new THREE.Color(options.rimColor ?? '#5efff4') },
      uSledReflectColor: { value: new THREE.Color(options.sledReflectColor ?? '#e87f24') },
    },
    vertexShader: WORLD_POS_VERT,
    fragmentShader: GLASS_CHART_FRAG,
  });
}
