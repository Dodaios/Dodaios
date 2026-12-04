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

export interface ShaftWallOptions {
  bayCount?: number;
  heatIntensity?: number;
  shaftBottomY?: number;
  shaftTopY?: number;
  zenithColor?: THREE.ColorRepresentation;
  upperShaftColor?: THREE.ColorRepresentation;
  midChasmColor?: THREE.ColorRepresentation;
  lowerAbyssColor?: THREE.ColorRepresentation;
  windowGlowColor?: THREE.ColorRepresentation;
}

export interface MidChasmMistOptions {
  opacity?: number;
  lowerColor?: THREE.ColorRepresentation;
  midColor?: THREE.ColorRepresentation;
  upperColor?: THREE.ColorRepresentation;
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

float valueNoiseWrapX(vec2 p, float periodX) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  float ix0 = mod(i.x, periodX);
  float ix1 = mod(i.x + 1.0, periodX);
  float a = hash21(vec2(ix0, i.y));
  float b = hash21(vec2(ix1, i.y));
  float c = hash21(vec2(ix0, i.y + 1.0));
  float d = hash21(vec2(ix1, i.y + 1.0));
  return mix(mix(a, b, u.x), mix(c, d, u.x), u.y);
}

float fbmWrapX(vec2 p, float periodX) {
  float v = 0.0;
  float amp = 0.5;
  float per = periodX;
  for (int i = 0; i < 3; i++) {
    v += amp * valueNoiseWrapX(p, per);
    p = p * 2.0 + vec2(0.0, 19.7);
    per *= 2.0;
    amp *= 0.5;
  }
  return v;
}

float gaussBand(float x, float center, float sharp) {
  float d = (x - center) * sharp;
  return exp(-d * d);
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
  float hShifted = clamp(h + heatWave * (1.0 - smoothstep(-0.55, 0.62, h)), -1.0, 1.0);

  // Multi-stop subterranean crimson-amber gradient rising richly to mid-shaft:
  // #1b0502 zenith -> #591507 upper-mid shaft -> #a62d0b mid-chasm -> #e05514 lower forge mist -> #ff992c molten floor
  vec3 col = mix(uAbyssColor, uMistColor, smoothstep(-0.88, -0.38, hShifted));
  col = mix(col, uMidChasmColor, smoothstep(-0.34, 0.12, hShifted));
  col = mix(col, uMidWallColor, smoothstep(0.08, 0.48, hShifted));
  col = mix(col, uZenithColor, smoothstep(0.46, 0.90, hShifted));

  // Distant colossal shaft pilaster shadows for vertiginous architectural depth
  float ribPattern = smoothstep(0.35, 0.85, abs(sin(az * 10.0)));
  float tierRing = smoothstep(0.72, 0.96, abs(sin(h * 18.0)));
  float wallMask = smoothstep(-0.62, -0.08, h) * (1.0 - smoothstep(0.06, 0.62, h));
  col *= 1.0 - wallMask * (ribPattern * 0.16 + tierRing * 0.10);

  // Billowing crimson-amber furnace haze rising from the lower forge mist into mid-shaft
  float mistLayer = fbm3(vec2(seamU * 9.0 + uTime * 0.012, h * 4.5 - uTime * 0.09));
  float mistZone = smoothstep(-0.68, -0.10, h) * (1.0 - smoothstep(0.02, 0.56, h));
  vec3 hazeTint = mix(uMidChasmColor, uMistColor, 1.0 - smoothstep(-0.24, 0.34, h));
  col += hazeTint * mistLayer * mistZone * 0.34 * uHeatIntensity;

  // Radial furnace pool core at the deep nadir (kept below bloom threshold 1.42)
  float nadirBase = max(0.0, -h);
  float nadirCore = nadirBase * nadirBase * nadirBase;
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

  if (uAbyssFloor > 0.5) {
    // Deep cavernous subterranean forge abyss: swirling smoky crimson-orange-gold furnace clouds
    // intersected by distant industrial slag-grate shadow crossbars (deterministic from uTime).
    float swirl = (1.0 - smoothstep(0.0, 1.1, radius)) * 0.48 + uTime * 0.028;
    float ca = cos(swirl);
    float sa = sin(swirl);
    vec2 p = mat2(ca, -sa, sa, ca) * (centered * uScale);

    vec2 w1 = vec2(
      fbm3(p * 0.62 + vec2(uTime * 0.04 + 2.3, -uTime * 0.03 + 1.1)),
      fbm3(p * 0.62 + vec2(-uTime * 0.035 + 7.4, uTime * 0.042 + 3.8))
    );
    float cloudA = fbm3(p * 1.15 + (w1 - 0.5) * 1.85 - vec2(uTime * 0.025, uTime * 0.02));
    float cloudB = fbm3(p * 2.65 - (w1 - 0.5) * 1.35 + vec2(uTime * 0.042, -uTime * 0.032));
    float cloudC = fbm3(p * 4.8 + vec2(w1.y * 1.4, -w1.x * 1.4 - uTime * 0.05));

    // Organic smoky molten vents & glowing convection plumes (zero coarse geometric webs)
    float veinBase = clamp(1.0 - abs(cloudB * 2.0 - 1.0), 0.0, 1.0);
    float hotVein = veinBase * veinBase * sqrt(veinBase) * (0.45 + 0.55 * cloudC);
    float radialCore = 1.0 - smoothstep(0.08, 1.06, radius);
    float centerFurnace = exp(-radius * radius * 2.15);
    float pulse = 0.94 + 0.06 * sin(uTime * 0.65 + cloudA * 5.0);

    float heat = clamp(cloudA * 0.48 + cloudB * 0.24 + hotVein * 0.34 + centerFurnace * 0.28, 0.0, 1.0);
    heat = clamp(heat * (0.62 + 0.48 * radialCore) + 0.14 * (1.0 - radialCore) * cloudA, 0.0, 1.0);

    // 4-stop cavernous volcanic smelter ramp: #3d0b03 -> #9c2608 -> #dc4e10 -> #ff992c
    vec3 col = mix(uCrustColor, uEmberColor, smoothstep(0.08, 0.42, heat));
    col = mix(col, uMagmaColor, smoothstep(0.38, 0.72, heat));
    col = mix(col, uCoreColor, smoothstep(0.70, 0.96, heat));

    // Fine distant industrial slag-grate shadow crossbars + concentric structural ring shadows
    vec2 gMajor = abs(fract(centered * 7.5 + 0.5) - 0.5);
    float majorBeam = 1.0 - smoothstep(0.026, 0.058, min(gMajor.x, gMajor.y));
    vec2 gMinor = abs(fract(centered * 22.5 + 0.5) - 0.5);
    float minorBar = 1.0 - smoothstep(0.028, 0.068, min(gMinor.x, gMinor.y));
    float ringTruss = 1.0 - smoothstep(0.022, 0.055, abs(fract(radius * 4.5 + 0.25) - 0.5));
    float grateMask = clamp(majorBeam * 0.72 + minorBar * 0.36 + ringTruss * 0.55, 0.0, 0.88);
    // Rising glowing smoke partially veils the distant grate crossbars for volumetric depth
    float smokeVeilOverGrate = smoothstep(0.32, 0.82, cloudA);
    col *= mix(1.0, 0.36, grateMask * (1.0 - smokeVeilOverGrate * 0.52));

    // Soft glowing furnace mist along the outer pit perimeter to blend seamlessly into shaft walls
    float edgeBlend = smoothstep(0.68, 1.0, radius);
    vec3 rimSmoke = mix(uEmberColor, uMagmaColor, 0.35 + 0.4 * cloudA);
    col = mix(col, rimSmoke * 0.85, edgeBlend * 0.55);

    float clampedIntensity = clamp(uIntensity, 0.45, 1.32);
    float hdrGain = mix(0.78, clampedIntensity * 1.18, smoothstep(0.22, 0.92, heat)) * pulse;
    vec3 finalCol = min(col * hdrGain, vec3(1.32, 0.92, 0.34));
    gl_FragColor = vec4(finalCol, 1.0);
    return;
  }

  // Crucible molten metal mode (W01 casting pit & W04 glass crucibles)
  float swirl = (1.0 - smoothstep(0.0, 1.05, radius)) * 0.52;
  vec2 p = centered * uScale;
  float ca = cos(swirl + uTime * 0.045);
  float sa = sin(swirl + uTime * 0.045);
  p = mat2(ca, -sa, sa, ca) * p;

  vec2 warp = vec2(
    fbm3(p * 0.72 + vec2(uTime * 0.06, -uTime * 0.04)),
    fbm3(p * 0.72 + vec2(-uTime * 0.05, uTime * 0.055) + vec2(5.2, 1.3))
  );
  float smokeVeil = fbm3(p * 1.45 - vec2(uTime * 0.035, uTime * 0.025) + warp * 0.8);
  vec2 cells = voronoiConvection(p + (warp - 0.5) * 1.25, uTime);

  float seam = 1.0 - smoothstep(0.015, 0.22, cells.y);
  float ripples = sin(radius * 22.0 - uTime * 1.1 + warp.x * 2.6) * 0.5 + 0.5;
  float centerHot = exp(-radius * radius * 3.4);
  float rimCooling = 1.0 - smoothstep(0.42, 1.0, radius);

  float heat = clamp(seam * 0.62 + ripples * 0.12 * rimCooling + centerHot * 0.36 + (warp.y - 0.44) * 0.22 - smokeVeil * 0.20, 0.0, 1.0);
  heat *= mix(0.28, 1.0, rimCooling);

  vec3 col = mix(uCrustColor, uEmberColor, smoothstep(0.06, 0.38, heat));
  col = mix(col, uMagmaColor, smoothstep(0.36, 0.72, heat));
  col = mix(col, uCoreColor, smoothstep(0.72, 0.96, heat));

  float ringGlow = gaussBand(radius, 0.24, 9.5) * (0.75 + 0.25 * sin(angle * 3.0 + uTime));
  col += uCoreColor * ringGlow * 0.10;

  vec3 abyssSmoke = vec3(0.09, 0.022, 0.012);
  float floorHaze = 0.16 * (1.0 - rimCooling * 0.65) * (0.6 + 0.4 * smokeVeil);
  col = mix(col, abyssSmoke, clamp(floorHaze, 0.0, 0.75));

  float clampedIntensity = clamp(uIntensity, 0.35, 1.55);
  float hdrGain = mix(0.62, clampedIntensity, smoothstep(0.30, 0.94, heat));
  vec3 finalCol = min(col * hdrGain, vec3(1.55, 1.08, 0.38));
  gl_FragColor = vec4(finalCol, 1.0);
}
`;

const SHAFT_WALL_VERT = /* glsl */ `
varying vec3 vWorldPos;
varying vec2 vUv;

void main() {
  vUv = uv;
  vec4 wp = modelMatrix * vec4(position, 1.0);
  vWorldPos = wp.xyz;
  gl_Position = projectionMatrix * viewMatrix * wp;
}
`;

const SHAFT_WALL_FRAG = /* glsl */ `
uniform float uTime;
uniform float uBayCount;
uniform float uHeatIntensity;
uniform float uShaftBottomY;
uniform float uShaftTopY;
uniform vec3 uZenithColor;
uniform vec3 uUpperShaftColor;
uniform vec3 uMidChasmColor;
uniform vec3 uLowerAbyssColor;
uniform vec3 uWindowGlowColor;

varying vec3 vWorldPos;
varying vec2 vUv;

${NOISE_GLSL}

void main() {
  float y = vWorldPos.y;
  float az = atan(vWorldPos.z, vWorldPos.x);
  float seamU = az / 6.2831853 + 0.5;

  // 24 towering vaulted architectural bays aligned cleanly with the 24 physical pilasters
  float bayPhase = seamU * uBayCount;
  float bayU = fract(bayPhase);
  float bayIdx = floor(mod(bayPhase, uBayCount));
  float dxBay = abs(bayU - 0.5) * 2.0;

  // Vertical industrial masonry/iron tiers (11 m per vaulted gallery story)
  float tierPhase = (y - uShaftBottomY) / 11.0;
  float tierV = fract(tierPhase);
  float tierIdx = floor(tierPhase);

  // Moody dark smoky iron-umber subterranean shaft backlit from the glowing furnace abyss below:
  vec3 atm = mix(uLowerAbyssColor, uMidChasmColor, smoothstep(-46.0, -10.0, y));
  atm = mix(atm, uUpperShaftColor, smoothstep(-6.0, 14.0, y));
  atm = mix(atm, uZenithColor, smoothstep(14.0, uShaftTopY, y));

  // Vaulted iron/masonry bay profile: deep vertical piers, arched crown, recessed horizontal catwalks
  float pierCol = smoothstep(0.64, 0.94, dxBay);
  float subMullion = smoothstep(0.84, 0.98, 1.0 - abs(dxBay - 0.46) * 6.0);
  float archRad = min(1.0, dxBay * 1.15);
  float archLine = 0.66 + 0.22 * sqrt(max(0.0, 1.0 - archRad * archRad));
  float spandrel = smoothstep(archLine - 0.035, archLine + 0.045, tierV);
  float cornice = (1.0 - smoothstep(0.02, 0.09, tierV)) + smoothstep(0.91, 0.98, tierV);

  // Extra recessed catwalk band cues aligned near major gallery levels (-28, -16, -5, +24)
  float gBand = max(
    max(gaussBand(y, -28.0, 0.72), gaussBand(y, -16.0, 0.72)),
    max(gaussBand(y, -5.0, 0.72), gaussBand(y, 24.0, 0.62))
  );
  float corniceUnderBounce = gaussBand(tierV, 0.89, 26.0) * (1.0 - pierCol * 0.65);

  // Weathered masonry & riveted iron plate micro-texture (100% seamless around azimuth)
  float wallGrain = fbmWrapX(vec2(seamU * 48.0, y * 0.36), 48.0);
  float plateCourses = 0.86 + 0.14 * sin(y * 2.85);
  float recessShade = (1.0 - pierCol * 0.62) * (1.0 - spandrel * 0.46) * (1.0 - subMullion * 0.24);
  recessShade *= (1.0 - clamp(cornice + gBand * 0.80, 0.0, 1.0) * 0.58);

  float lowGlowFactor = 1.0 - smoothstep(-34.0, 8.0, y);
  vec3 wallCol = atm * (0.24 + 0.52 * recessShade) * (0.72 + 0.48 * wallGrain) * plateCourses;
  wallCol += mix(uMidChasmColor, uLowerAbyssColor, lowGlowFactor) * corniceUnderBounce * 0.28;

  // Warm glowing arched furnace windows & horizontal smelter vents in lower/mid shaft (Y < +8 m)
  float winHeightMask = smoothstep(-51.0, -41.0, y) * (1.0 - smoothstep(5.0, 10.5, y));
  float winSeed = hash21(vec2(bayIdx + 2.7, tierIdx * 9.1 + 1.3));
  float bayActive = smoothstep(0.20, 0.36, winSeed);

  float winHalfW = 0.42;
  float winXNorm = min(1.0, dxBay / winHalfW);
  float winArchTop = 0.50 + 0.16 * sqrt(max(0.0, 1.0 - winXNorm * winXNorm));
  float inArchWin = (1.0 - smoothstep(winHalfW - 0.03, winHalfW + 0.02, dxBay))
    * smoothstep(0.18, 0.22, tierV)
    * (1.0 - smoothstep(winArchTop - 0.025, winArchTop + 0.025, tierV));

  // Fine industrial cast-iron window muntins (3 vertical panes x 2 transoms)
  float vMuntin = smoothstep(0.055, 0.12, abs(fract((bayU - 0.5) * 6.0) - 0.5));
  float hMuntin = smoothstep(0.045, 0.11, abs(fract(tierV * 6.0) - 0.5));
  float archWindow = inArchWin * vMuntin * hMuntin;

  // Horizontal smelter vent louvers nestled just below each furnace bay sill
  float ventSlit = (1.0 - smoothstep(0.56, 0.62, dxBay))
    * smoothstep(0.075, 0.095, tierV) * (1.0 - smoothstep(0.125, 0.145, tierV))
    * smoothstep(0.15, 0.65, sin(bayU * 62.8318));

  float winFireNoise = fbmWrapX(vec2(seamU * 48.0 + 3.1, y * 0.58 - uTime * 0.45 + 1.7), 48.0);
  float winFlicker = 0.90 + 0.10 * sin(uTime * 1.1 + winSeed * 37.0 + tierIdx * 2.1);
  float winIntensity = (archWindow * 1.0 + ventSlit * 0.72) * winHeightMask * bayActive * winFlicker;

  // Soft fiery furnace spill illuminating the brick/iron arch frame around active windows
  float winHalo = (1.0 - smoothstep(0.32, 0.66, dxBay))
    * smoothstep(0.06, 0.26, tierV) * (1.0 - smoothstep(0.64, 0.84, tierV))
    * winHeightMask * bayActive;
  vec3 furnaceLight = mix(uLowerAbyssColor, uWindowGlowColor, clamp(0.32 + 0.52 * winFireNoise + (1.0 - tierV) * 0.28, 0.0, 1.0));
  wallCol += uLowerAbyssColor * winHalo * 0.24;

  // Drifting volumetric warm furnace smoke billows rising across the shaft walls (seamless & deterministic)
  float smokeA = fbmWrapX(vec2(seamU * 10.0 + uTime * 0.014 + 1.4, y * 0.036 - uTime * 0.095 + 2.3), 10.0);
  float smokeB = fbmWrapX(vec2(seamU * 20.0 - uTime * 0.020 + 5.2, y * 0.078 - uTime * 0.165 + 0.8), 20.0);
  float smokeBillow = smoothstep(0.20, 0.86, smokeA * 0.62 + smokeB * 0.38);

  // Blend vaulted architecture with luminous subterranean crimson-amber atmospheric depth fog
  float fogFill = mix(0.46, 0.18, smoothstep(-34.0, 22.0, y));
  vec3 col = mix(wallCol, atm * (0.82 + 0.34 * smokeBillow), fogFill);

  // Add glowing furnace windows softly veiled by foreground smoke billows
  col += furnaceLight * winIntensity * (0.82 - smokeBillow * 0.26) * uHeatIntensity;

  // Add luminous billowing crimson-amber furnace smoke clouds rising out of the lower chasm
  float smokeZone = (1.0 - smoothstep(-16.0, 32.0, y)) * smoothstep(-55.0, -40.0, y);
  vec3 smokeTint = mix(uMidChasmColor, uLowerAbyssColor, lowGlowFactor);
  col += smokeTint * smokeBillow * smokeZone * 0.26 * uHeatIntensity;

  // Strictly capped <= 1.25 so zero bloom blowout occurs while maintaining rich fiery depth
  col = min(col, vec3(1.18, 0.84, 0.38));
  gl_FragColor = vec4(col, 1.0);
}
`;

const MID_CHASM_MIST_FRAG = /* glsl */ `
uniform float uTime;
uniform float uOpacity;
uniform vec3 uLowerColor;
uniform vec3 uMidColor;
uniform vec3 uUpperColor;

varying vec3 vWorldPos;
varying vec2 vUv;

${NOISE_GLSL}

void main() {
  float az = atan(vWorldPos.z, vWorldPos.x);
  float seamU = az / 6.2831853 + 0.5;

  // Soft vertical envelope so top & bottom edges dissolve invisibly into the shaft air
  float vertFade = smoothstep(0.0, 0.28, vUv.y) * (1.0 - smoothstep(0.16, 1.0, vUv.y));

  // Two seamless upward-drifting billowing crimson-amber mist layers (100% deterministic)
  float m1 = fbmWrapX(vec2(seamU * 8.0 + uTime * 0.016 + 0.7, vUv.y * 2.4 - uTime * 0.085 + 1.9), 8.0);
  float m2 = fbmWrapX(vec2(seamU * 16.0 - uTime * 0.022 + 3.4, vUv.y * 4.8 - uTime * 0.14 + 4.1), 16.0);
  float cloud = smoothstep(0.18, 0.88, m1 * 0.62 + m2 * 0.38);

  float alpha = vertFade * (0.42 + 0.58 * cloud) * uOpacity;
  if (alpha < 0.004) discard;

  vec3 col = mix(uLowerColor, uMidColor, smoothstep(0.08, 0.56, vUv.y));
  col = mix(col, uUpperColor, smoothstep(0.52, 0.96, vUv.y));
  col *= 0.86 + 0.32 * cloud;
  col = min(col, vec3(1.15, 0.78, 0.34));

  gl_FragColor = vec4(col, clamp(alpha, 0.0, 0.52));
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
  float vertMask = smoothstep(0.0, 0.18, vUv.y) * (1.0 - smoothstep(0.38, 1.0, vUv.y));

  // Layered rising procedural value-noise billows (100% deterministic from uTime)
  vec2 driftUv = vUv * vec2(2.6, 3.0) + vec2(vSeed * 11.3, -uTime * 0.24 - vSeed * 5.7);
  float n1 = fbm3(driftUv);
  float n2 = fbm3(driftUv * 1.85 + vec2(n1 * 0.9, -uTime * 0.14));
  float billow = smoothstep(0.18, 0.78, n1 * 0.58 + n2 * 0.42);

  float alpha = radialMask * vertMask * billow * uOpacity * vInstAlpha;
  if (alpha < 0.004) discard;

  // Warm crimson-orange abyssal under-lighting from below + cool industrial top fill
  float underLight = (1.0 - smoothstep(0.04, 0.84, vUv.y)) * (0.50 + 0.50 * (1.0 - n2));
  float topRim = smoothstep(0.42, 0.96, vUv.y) * n1;

  vec3 col = mix(uSmokeColor, uUnderGlowColor, underLight * 0.82);
  col = mix(col, uCoolRimColor, topRim * 0.26);

  // Keep steam strictly below selective bloom threshold (1.42)
  col = min(col, vec3(1.12, 0.82, 0.48));
  gl_FragColor = vec4(col, clamp(alpha, 0.0, 0.85));
}
`;

export function createAbyssDomeMaterial(options: AbyssDomeOptions = {}): THREE.ShaderMaterial {
  return new THREE.ShaderMaterial({
    name: 'FactoryAbyssDomeShader', side: THREE.BackSide, depthWrite: false, fog: false, toneMapped: false,
    uniforms: {
      uTime: { value: 0 },
      uHeatIntensity: { value: options.heatIntensity ?? 1.0 },
      uZenithColor: { value: new THREE.Color(options.zenithColor ?? '#090302') },
      uMidWallColor: { value: new THREE.Color(options.midWallColor ?? '#1c0704') },
      uMidChasmColor: { value: new THREE.Color(options.midChasmColor ?? '#4a1406') },
      uMistColor: { value: new THREE.Color(options.mistColor ?? '#b43c0c') },
      uAbyssColor: { value: new THREE.Color(options.abyssColor ?? '#f08622') },
    },
    vertexShader: ABYSS_DOME_VERT, fragmentShader: ABYSS_DOME_FRAG,
  });
}

export function createShaftWallShaderMaterial(options: ShaftWallOptions = {}): THREE.ShaderMaterial {
  return new THREE.ShaderMaterial({
    name: 'FactoryShaftWallShader', side: THREE.BackSide, depthWrite: true, fog: false, toneMapped: false,
    uniforms: {
      uTime: { value: 0 },
      uBayCount: { value: options.bayCount ?? 24.0 },
      uHeatIntensity: { value: options.heatIntensity ?? 1.0 },
      uShaftBottomY: { value: options.shaftBottomY ?? -55.0 },
      uShaftTopY: { value: options.shaftTopY ?? 48.0 },
      uZenithColor: { value: new THREE.Color(options.zenithColor ?? '#090302') },
      uUpperShaftColor: { value: new THREE.Color(options.upperShaftColor ?? '#1c0704') },
      uMidChasmColor: { value: new THREE.Color(options.midChasmColor ?? '#4a1406') },
      uLowerAbyssColor: { value: new THREE.Color(options.lowerAbyssColor ?? '#b43c0c') },
      uWindowGlowColor: { value: new THREE.Color(options.windowGlowColor ?? '#ff9a2e') },
    },
    vertexShader: SHAFT_WALL_VERT, fragmentShader: SHAFT_WALL_FRAG,
  });
}

export function createMidChasmMistMaterial(options: MidChasmMistOptions = {}): THREE.ShaderMaterial {
  return new THREE.ShaderMaterial({
    name: 'FactoryMidChasmMistShader', side: THREE.BackSide, transparent: true,
    depthWrite: false, fog: false, toneMapped: false, blending: THREE.NormalBlending,
    uniforms: {
      uTime: { value: 0 },
      uOpacity: { value: options.opacity ?? 0.24 },
      uLowerColor: { value: new THREE.Color(options.lowerColor ?? '#b8400d') },
      uMidColor: { value: new THREE.Color(options.midColor ?? '#541807') },
      uUpperColor: { value: new THREE.Color(options.upperColor ?? '#210904') },
    },
    vertexShader: SHAFT_WALL_VERT, fragmentShader: MID_CHASM_MIST_FRAG,
  });
}

export function createMoltenPoolMaterial(options: MoltenPoolOptions = {}): THREE.ShaderMaterial {
  const isAbyssFloor = options.abyssFloor ?? false;
  const rawIntensity = options.intensity ?? (isAbyssFloor ? 0.92 : 1.0);
  const clampedIntensity = Math.min(Math.max(rawIntensity, 0.35), isAbyssFloor ? 1.32 : 1.55);
  return new THREE.ShaderMaterial({
    name: 'FactoryMoltenPoolShader', side: THREE.FrontSide, depthWrite: true, fog: false, toneMapped: false,
    uniforms: {
      uTime: { value: 0 },
      uIntensity: { value: clampedIntensity },
      uScale: { value: options.scale ?? 4.5 },
      uAbyssFloor: { value: isAbyssFloor ? 1.0 : 0.0 },
      uCrustColor: { value: new THREE.Color(options.crustColor ?? (isAbyssFloor ? '#3d0b03' : '#2b0602')) },
      uEmberColor: { value: new THREE.Color(options.emberColor ?? (isAbyssFloor ? '#9c2608' : '#7a1905')) },
      uMagmaColor: { value: new THREE.Color(options.magmaColor ?? (isAbyssFloor ? '#dc4e10' : '#d9480c')) },
      uCoreColor: { value: new THREE.Color(options.coreColor ?? (isAbyssFloor ? '#ff992c' : '#ff9b2e')) },
    },
    vertexShader: MOLTEN_POOL_VERT, fragmentShader: MOLTEN_POOL_FRAG,
  });
}

export function createSteamPlumeMaterial(options: SteamPlumeOptions = {}): THREE.ShaderMaterial {
  const billboard = options.billboard ?? false;
  const useInstancedPhase = options.useInstancedPhase ?? false;
  return new THREE.ShaderMaterial({
    name: 'FactorySteamPlumeShader', transparent: true, depthWrite: false,
    side: THREE.DoubleSide, blending: THREE.NormalBlending, fog: false, toneMapped: false,
    uniforms: {
      uTime: { value: 0 },
      uOpacity: { value: options.opacity ?? 0.42 },
      uSmokeColor: { value: new THREE.Color(options.smokeColor ?? '#724c3d') },
      uUnderGlowColor: { value: new THREE.Color(options.underGlowColor ?? '#ff6c1e') },
      uCoolRimColor: { value: new THREE.Color(options.coolRimColor ?? '#90a6bd') },
    },
    vertexShader: buildSteamVert(billboard, useInstancedPhase), fragmentShader: STEAM_PLUME_FRAG,
  });
}
