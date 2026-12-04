import * as THREE from 'three';

export interface AbyssDomeOptions {
  heatIntensity?: number;
  zenithColor?: THREE.ColorRepresentation;
  midWallColor?: THREE.ColorRepresentation;
  midChasmColor?: THREE.ColorRepresentation;
  mistColor?: THREE.ColorRepresentation;
  abyssColor?: THREE.ColorRepresentation;
}

export interface MoltenPoolOptions {
  intensity?: number;
  scale?: number;
  abyssFloor?: boolean;
  crustColor?: THREE.ColorRepresentation;
  emberColor?: THREE.ColorRepresentation;
  magmaColor?: THREE.ColorRepresentation;
  coreColor?: THREE.ColorRepresentation;
}

export interface SteamPlumeOptions {
  opacity?: number;
  billboard?: boolean;
  useInstancedPhase?: boolean;
  smokeColor?: THREE.ColorRepresentation;
  underGlowColor?: THREE.ColorRepresentation;
  coolRimColor?: THREE.ColorRepresentation;
}

const NOISE_GLSL = /* glsl */ `
float hash21(vec2 p) {
  p = fract(p * vec2(234.34, 435.345));
  p += dot(p, p + 34.23);
  return fract(p.x * p.y);
}

float valueNoise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  float a = hash21(i);
  float b = hash21(i + vec2(1.0, 0.0));
  float c = hash21(i + vec2(0.0, 1.0));
  float d = hash21(i + vec2(1.0, 1.0));
  return mix(mix(a, b, u.x), mix(c, d, u.x), u.y);
}

float fbm3(vec2 p) {
  float v = 0.0;
  float amp = 0.5;
  mat2 rot = mat2(0.80, 0.60, -0.60, 0.80);
  for (int i = 0; i < 3; i++) {
    v += amp * valueNoise(p);
    p = rot * p * 2.04 + vec2(17.1, 31.7);
    amp *= 0.5;
  }
  return v;
}
`;

const ABYSS_DOME_VERT = /* glsl */ `
varying vec3 vDir;

void main() {
  vDir = normalize(position);
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}
`;

const ABYSS_DOME_FRAG = /* glsl */ `
uniform float uTime;
uniform float uHeatIntensity;
uniform vec3 uZenithColor;
uniform vec3 uMidWallColor;
uniform vec3 uMidChasmColor;
uniform vec3 uMistColor;
uniform vec3 uAbyssColor;

varying vec3 vDir;

${NOISE_GLSL}

void main() {
  vec3 d = normalize(vDir);
  float h = clamp(d.y, -1.0, 1.0);
  float az = atan(d.z, d.x);

  // Seamless cylindrical UVs wrapped across the chasm shaft circumference
  float seamU = az / 6.2831853 + 0.5;
  vec2 bandUv = vec2(seamU * 14.0, h * 5.0 - uTime * 0.075);

  // Subtle layered heat-shimmer bands rising from the subterranean furnace
  float shimmer = fbm3(bandUv + vec2(0.0, sin(az * 4.0 + uTime * 0.25) * 0.12));
  float fineBand = sin((h * 22.0 - uTime * 0.55) + shimmer * 3.8) * 0.5 + 0.5;
  float heatWave = (shimmer - 0.5) * 0.075 + (fineBand - 0.5) * 0.025;
  float hShifted = clamp(h + heatWave * smoothstep(0.62, -0.55, h), -1.0, 1.0);

  // Multi-stop subterranean crimson-amber gradient rising richly to mid-shaft:
  // #140402 zenith -> #4d1207 upper-mid shaft -> #8e2409 mid-chasm -> #c83f0d lower forge mist -> #ff8e24 molten floor
  vec3 col = mix(uAbyssColor, uMistColor, smoothstep(-0.88, -0.38, hShifted));
  col = mix(col, uMidChasmColor, smoothstep(-0.34, 0.12, hShifted));
  col = mix(col, uMidWallColor, smoothstep(0.08, 0.48, hShifted));
  col = mix(col, uZenithColor, smoothstep(0.46, 0.90, hShifted));

  // Distant colossal shaft pilaster shadows for vertiginous architectural depth
  float ribPattern = smoothstep(0.35, 0.85, abs(sin(az * 10.0)));
  float tierRing = smoothstep(0.72, 0.96, abs(sin(h * 18.0)));
  float wallMask = smoothstep(-0.62, -0.08, h) * smoothstep(0.62, 0.06, h);
  col *= 1.0 - wallMask * (ribPattern * 0.16 + tierRing * 0.10);

  // Billowing crimson-amber furnace haze rising from the lower forge mist into mid-shaft
  float mistLayer = fbm3(vec2(seamU * 9.0 + uTime * 0.012, h * 4.5 - uTime * 0.09));
  float mistZone = smoothstep(-0.68, -0.10, h) * smoothstep(0.56, 0.02, h);
  vec3 hazeTint = mix(uMidChasmColor, uMistColor, smoothstep(0.34, -0.24, h));
  col += hazeTint * mistLayer * mistZone * 0.34 * uHeatIntensity;

  // Radial furnace pool core at the deep nadir (kept below bloom threshold 1.45)
  float nadirCore = pow(max(0.0, -h), 2.8);
  float corePulse = 0.94 + 0.06 * sin(uTime * 0.7 + shimmer * 4.0);
  col += uAbyssColor * nadirCore * (0.34 + 0.24 * shimmer) * corePulse * uHeatIntensity;

  // Gentle vignette darkening only the uppermost soot dome
  float zenithVignette = smoothstep(0.50, 0.98, h);
  col *= mix(1.0, 0.72, zenithVignette);
  col = min(col, vec3(1.36, 0.78, 0.26));

  gl_FragColor = vec4(col, 1.0);
}
`;

const MOLTEN_POOL_VERT = /* glsl */ `
varying vec2 vUv;
varying vec3 vLocalPos;

void main() {
  vUv = uv;
  vLocalPos = position;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}
`;

const MOLTEN_POOL_FRAG = /* glsl */ `
uniform float uTime;
uniform float uIntensity;
uniform float uScale;
uniform float uAbyssFloor;
uniform vec3 uCrustColor;
uniform vec3 uEmberColor;
uniform vec3 uMagmaColor;
uniform vec3 uCoreColor;

varying vec2 vUv;
varying vec3 vLocalPos;

${NOISE_GLSL}

// Cellular magma convection distance field (returns vec2(minDist, edgeRidge))
vec2 voronoiConvection(vec2 x, float t) {
  vec2 n = floor(x);
  vec2 f = fract(x);
  float md1 = 8.0;
  float md2 = 8.0;
  for (int j = -1; j <= 1; j++) {
    for (int i = -1; i <= 1; i++) {
      vec2 g = vec2(float(i), float(j));
      float h1 = hash21(n + g);
      float h2 = hash21(n + g + vec2(41.7, 19.3));
      vec2 o = 0.5 + 0.36 * sin(t * 0.38 + 6.28318 * vec2(h1, h2));
      vec2 r = g + o - f;
      float d = dot(r, r);
      if (d < md1) {
        md2 = md1;
        md1 = d;
      } else if (d < md2) {
        md2 = d;
      }
    }
  }
  return vec2(sqrt(md1), sqrt(md2) - sqrt(md1));
}

void main() {
  vec2 centered = vUv * 2.0 - 1.0;
  float radius = length(centered);
  float angle = atan(centered.y, centered.x);

  // Subtle convective swirl + dual-scale domain warp for fine subterranean slag texture
  float swirl = (1.0 - smoothstep(0.0, 1.05, radius)) * 0.52;
  float effectiveScale = mix(uScale, uScale * 1.65, uAbyssFloor);
  vec2 p = centered * effectiveScale;
  float ca = cos(swirl + uTime * 0.045);
  float sa = sin(swirl + uTime * 0.045);
  p = mat2(ca, -sa, sa, ca) * p;

  vec2 warp = vec2(
    fbm3(p * 0.72 + vec2(uTime * 0.06, -uTime * 0.04)),
    fbm3(p * 0.72 + vec2(-uTime * 0.05, uTime * 0.055) + vec2(5.2, 1.3))
  );
  float smokeVeil = fbm3(p * 1.45 - vec2(uTime * 0.035, uTime * 0.025) + warp * 0.8);
  vec2 cells = voronoiConvection(p + (warp - 0.5) * 1.25, uTime);

  // Narrow hot convection fissures between cooled dark-crimson slag islands
  float seam = 1.0 - smoothstep(0.015, mix(0.22, 0.16, uAbyssFloor), cells.y);
  float ripples = sin(radius * 22.0 - uTime * 1.1 + warp.x * 2.6) * 0.5 + 0.5;
  float centerHot = exp(-radius * radius * mix(3.4, 2.2, uAbyssFloor));
  float rimCooling = smoothstep(1.0, 0.42, radius);

  float heat = clamp(
    seam * 0.62 + ripples * 0.12 * rimCooling + centerHot * 0.36 + (warp.y - 0.44) * 0.22 - smokeVeil * 0.20,
    0.0,
    1.0
  );
  heat *= mix(0.28, 1.0, rimCooling);

  // 4-stop subterranean forge ramp:
  // #2b0602 deep slag -> #7a1905 crimson ember -> #d9480c molten orange -> #ff9b2e hot seam
  vec3 col = mix(uCrustColor, uEmberColor, smoothstep(0.06, 0.38, heat));
  col = mix(col, uMagmaColor, smoothstep(0.36, 0.72, heat));
  col = mix(col, uCoreColor, smoothstep(0.72, 0.96, heat));

  // Subtle crucible meniscus ring (suppressed on vast abyssal floor)
  float ringGlow = exp(-pow((radius - 0.24) * 9.5, 2.0)) * (0.75 + 0.25 * sin(angle * 3.0 + uTime));
  col += uCoreColor * ringGlow * mix(0.10, 0.0, uAbyssFloor);

  // Deep atmospheric soot-crimson mist around outer forge pit floor
  vec3 abyssSmoke = vec3(0.09, 0.022, 0.012);
  float floorHaze = mix(0.16, 0.52, uAbyssFloor) * (1.0 - rimCooling * 0.65) * (0.6 + 0.4 * smokeVeil);
  col = mix(col, abyssSmoke, clamp(floorHaze, 0.0, 0.75));

  // Controlled HDR gain: max 1.55 on narrow hottest ember seams, never whiteout
  float clampedIntensity = clamp(uIntensity, 0.35, 1.55);
  float hdrGain = mix(0.62, clampedIntensity, smoothstep(0.30, 0.94, heat));
  vec3 finalCol = min(col * hdrGain, vec3(1.55, 1.08, 0.38));
  gl_FragColor = vec4(finalCol, 1.0);
}
`;

function buildSteamVert(billboard: boolean, useInstancedPhase: boolean): string {
  return /* glsl */ `
${useInstancedPhase ? 'attribute vec2 aSteamMeta;' : ''}
varying vec2 vUv;
varying float vSeed;
varying float vInstAlpha;

void main() {
  vUv = uv;
  ${useInstancedPhase ? 'vSeed = aSteamMeta.x; vInstAlpha = aSteamMeta.y;' : 'vSeed = 0.0; vInstAlpha = 1.0;'}

  #ifdef USE_INSTANCING
    vec3 instPos = vec3(instanceMatrix[3][0], instanceMatrix[3][1], instanceMatrix[3][2]);
    float sx = length(vec3(instanceMatrix[0][0], instanceMatrix[0][1], instanceMatrix[0][2]));
    float sy = length(vec3(instanceMatrix[1][0], instanceMatrix[1][1], instanceMatrix[1][2]));
    ${
      billboard
        ? /* glsl */ `
    vec4 mvCenter = modelViewMatrix * vec4(instPos, 1.0);
    mvCenter.xy += position.xy * vec2(sx, sy);
    gl_Position = projectionMatrix * mvCenter;
    `
        : /* glsl */ `
    gl_Position = projectionMatrix * modelViewMatrix * instanceMatrix * vec4(position, 1.0);
    `
    }
  #else
    ${
      billboard
        ? /* glsl */ `
    vec4 mvCenter = modelViewMatrix * vec4(0.0, 0.0, 0.0, 1.0);
    float sx = length(vec3(modelMatrix[0][0], modelMatrix[0][1], modelMatrix[0][2]));
    float sy = length(vec3(modelMatrix[1][0], modelMatrix[1][1], modelMatrix[1][2]));
    mvCenter.xy += position.xy * vec2(sx, sy);
    gl_Position = projectionMatrix * mvCenter;
    `
        : /* glsl */ `
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
    `
    }
  #endif
}
`;
}

const STEAM_PLUME_FRAG = /* glsl */ `
uniform float uTime;
uniform float uOpacity;
uniform vec3 uSmokeColor;
uniform vec3 uUnderGlowColor;
uniform vec3 uCoolRimColor;

varying vec2 vUv;
varying float vSeed;
varying float vInstAlpha;

${NOISE_GLSL}

void main() {
  vec2 centered = vUv * 2.0 - 1.0;
  float radialDist = length(centered * vec2(1.08, 1.0));
  float radialMask = 1.0 - smoothstep(0.22, 0.96, radialDist);

  // Vertical feathering so the plume tapers gently at bottom intake and top dissipation
  float vertMask = smoothstep(0.0, 0.24, vUv.y) * smoothstep(1.0, 0.52, vUv.y);

  // Layered rising procedural value-noise billows (100% deterministic from uTime)
  vec2 driftUv = vUv * vec2(2.6, 3.0) + vec2(vSeed * 11.3, -uTime * 0.24 - vSeed * 5.7);
  float n1 = fbm3(driftUv);
  float n2 = fbm3(driftUv * 1.85 + vec2(n1 * 0.9, -uTime * 0.14));
  float billow = smoothstep(0.24, 0.82, n1 * 0.58 + n2 * 0.42);

  float alpha = radialMask * vertMask * billow * uOpacity * vInstAlpha;
  if (alpha < 0.004) discard;

  // Warm orange abyssal under-lighting from below + cool industrial top fill
  float underLight = smoothstep(0.78, 0.05, vUv.y) * (0.45 + 0.55 * (1.0 - n2));
  float topRim = smoothstep(0.35, 0.95, vUv.y) * n1;

  vec3 col = mix(uSmokeColor, uUnderGlowColor, underLight * 0.72);
  col = mix(col, uCoolRimColor, topRim * 0.32);

  // Keep steam strictly below selective bloom threshold (1.08)
  col = min(col, vec3(0.95));
  gl_FragColor = vec4(col, clamp(alpha, 0.0, 0.85));
}
`;

export function createAbyssDomeMaterial(options: AbyssDomeOptions = {}): THREE.ShaderMaterial {
  return new THREE.ShaderMaterial({
    name: 'FactoryAbyssDomeShader',
    side: THREE.BackSide,
    depthWrite: false,
    fog: false,
    toneMapped: false,
    uniforms: {
      uTime: { value: 0 },
      uHeatIntensity: { value: options.heatIntensity ?? 1.0 },
      uZenithColor: { value: new THREE.Color(options.zenithColor ?? '#140402') },
      uMidWallColor: { value: new THREE.Color(options.midWallColor ?? '#4d1207') },
      uMidChasmColor: { value: new THREE.Color(options.midChasmColor ?? '#8e2409') },
      uMistColor: { value: new THREE.Color(options.mistColor ?? '#c83f0d') },
      uAbyssColor: { value: new THREE.Color(options.abyssColor ?? '#ff8e24') },
    },
    vertexShader: ABYSS_DOME_VERT,
    fragmentShader: ABYSS_DOME_FRAG,
  });
}

export function createMoltenPoolMaterial(options: MoltenPoolOptions = {}): THREE.ShaderMaterial {
  const isAbyssFloor = options.abyssFloor ?? false;
  const rawIntensity = options.intensity ?? (isAbyssFloor ? 0.92 : 1.0);
  const clampedIntensity = Math.min(Math.max(rawIntensity, 0.35), isAbyssFloor ? 1.15 : 1.55);
  return new THREE.ShaderMaterial({
    name: 'FactoryMoltenPoolShader',
    side: THREE.FrontSide,
    depthWrite: true,
    fog: false,
    toneMapped: false,
    uniforms: {
      uTime: { value: 0 },
      uIntensity: { value: clampedIntensity },
      uScale: { value: options.scale ?? 4.5 },
      uAbyssFloor: { value: isAbyssFloor ? 1.0 : 0.0 },
      uCrustColor: { value: new THREE.Color(options.crustColor ?? '#2b0602') },
      uEmberColor: { value: new THREE.Color(options.emberColor ?? '#7a1905') },
      uMagmaColor: { value: new THREE.Color(options.magmaColor ?? '#d9480c') },
      uCoreColor: { value: new THREE.Color(options.coreColor ?? '#ff9b2e') },
    },
    vertexShader: MOLTEN_POOL_VERT,
    fragmentShader: MOLTEN_POOL_FRAG,
  });
}

export function createSteamPlumeMaterial(options: SteamPlumeOptions = {}): THREE.ShaderMaterial {
  const billboard = options.billboard ?? false;
  const useInstancedPhase = options.useInstancedPhase ?? false;
  return new THREE.ShaderMaterial({
    name: 'FactorySteamPlumeShader',
    transparent: true,
    depthWrite: false,
    side: THREE.DoubleSide,
    blending: THREE.NormalBlending,
    fog: false,
    toneMapped: false,
    uniforms: {
      uTime: { value: 0 },
      uOpacity: { value: options.opacity ?? 0.56 },
      uSmokeColor: { value: new THREE.Color(options.smokeColor ?? '#6d574d') },
      uUnderGlowColor: { value: new THREE.Color(options.underGlowColor ?? '#e86a20') },
      uCoolRimColor: { value: new THREE.Color(options.coolRimColor ?? '#8ca2b8') },
    },
    vertexShader: buildSteamVert(billboard, useInstancedPhase),
    fragmentShader: STEAM_PLUME_FRAG,
  });
}
