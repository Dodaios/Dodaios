import { Material, type MeshStandardMaterial, type WebGLProgramParametersWithUniforms } from "three";

/**
 * World-Space Triplanar Industrial PBR Surface Shader Patch.
 *
 * Injects deterministic, zero-time-dependency 3D procedural patina, vertical
 * oil streaks, chamfer/rivet edge wear, world-space hammered normal relief,
 * and abyssal crimson-amber under-bounce into any `MeshStandardMaterial`
 * (`Mesh`, `InstancedMesh`, `SkinnedMesh`, and `BatchedMesh`) with zero extra
 * draw calls and zero extra triangles.
 */

export interface IndustrialSurfaceOptions {
  /** Multiplier for patina mottling, oil streaks, and roughness variation (default 1.0). */
  grainStrength?: number;
  /** Multiplier for metallic chamfer gleam and ceramic bevel hairlines (default 1.0). */
  edgeWear?: number;
  /** Multiplier for crimson-amber subterranean furnace under-bounce (default 1.0). */
  abyssBounce?: number;
  /** Multiplier for view-independent world-space procedural bump relief (default 1.0). */
  normalBump?: number;
}

const PATCH_FLAG = "industrialSurfacePatched";
const CACHE_KEY = "industrial-pbr-v1";

const VERT_PARS = /* glsl */ `
#include <common>
varying vec3 vIndWPos;
varying vec3 vIndWNorm;
`;

const VERT_NORMAL = /* glsl */ `
#include <defaultnormal_vertex>
vec3 indN = objectNormal;
#ifdef USE_BATCHING
  mat3 indBm = mat3( batchingMatrix );
  indN /= max( vec3( dot( indBm[ 0 ], indBm[ 0 ] ), dot( indBm[ 1 ], indBm[ 1 ] ), dot( indBm[ 2 ], indBm[ 2 ] ) ), vec3( 1e-6 ) );
  indN = indBm * indN;
#endif
#ifdef USE_INSTANCING
  mat3 indIm = mat3( instanceMatrix );
  indN /= max( vec3( dot( indIm[ 0 ], indIm[ 0 ] ), dot( indIm[ 1 ], indIm[ 1 ] ), dot( indIm[ 2 ], indIm[ 2 ] ) ), vec3( 1e-6 ) );
  indN = indIm * indN;
#endif
mat3 indMm = mat3( modelMatrix );
indN /= max( vec3( dot( indMm[ 0 ], indMm[ 0 ] ), dot( indMm[ 1 ], indMm[ 1 ] ), dot( indMm[ 2 ], indMm[ 2 ] ) ), vec3( 1e-6 ) );
vec3 indWN = indMm * indN;
vIndWNorm = length( indWN ) > 1e-6 ? normalize( indWN ) : vec3( 0.0, 1.0, 0.0 );
`;

const VERT_WORLDPOS = /* glsl */ `
#include <worldpos_vertex>
vec4 indWp = vec4( transformed, 1.0 );
#ifdef USE_BATCHING
  indWp = batchingMatrix * indWp;
#endif
#ifdef USE_INSTANCING
  indWp = instanceMatrix * indWp;
#endif
indWp = modelMatrix * indWp;
vIndWPos = indWp.xyz;
`;

const FRAG_PARS = /* glsl */ `
#include <common>
uniform float uIndGrain;
uniform float uIndEdgeWear;
uniform float uIndAbyssBounce;
uniform float uIndNormalBump;
varying vec3 vIndWPos;
varying vec3 vIndWNorm;

float indHash3( vec3 p ) {
  p = fract( p * 0.1031 );
  p += dot( p, p.yzx + 33.33 );
  return fract( ( p.x + p.y ) * p.z );
}

float indVal3( vec3 p ) {
  vec3 i = floor( p ), f = fract( p ), u = f * f * ( 3.0 - 2.0 * f );
  float a = indHash3( i ), b = indHash3( i + vec3( 1.0, 0.0, 0.0 ) );
  float c = indHash3( i + vec3( 0.0, 1.0, 0.0 ) ), d = indHash3( i + vec3( 1.0, 1.0, 0.0 ) );
  float e = indHash3( i + vec3( 0.0, 0.0, 1.0 ) ), g = indHash3( i + vec3( 1.0, 0.0, 1.0 ) );
  float h = indHash3( i + vec3( 0.0, 1.0, 1.0 ) ), k = indHash3( i + vec3( 1.0, 1.0, 1.0 ) );
  return mix( mix( mix( a, b, u.x ), mix( c, d, u.x ), u.y ), mix( mix( e, g, u.x ), mix( h, k, u.x ), u.y ), u.z );
}

vec4 indNoise3Grad( vec3 p ) {
  vec3 i = floor( p ), f = fract( p ), u = f * f * ( 3.0 - 2.0 * f ), du = 6.0 * f * ( 1.0 - f );
  float a = indHash3( i ), b = indHash3( i + vec3( 1.0, 0.0, 0.0 ) );
  float c = indHash3( i + vec3( 0.0, 1.0, 0.0 ) ), d = indHash3( i + vec3( 1.0, 1.0, 0.0 ) );
  float e = indHash3( i + vec3( 0.0, 0.0, 1.0 ) ), g = indHash3( i + vec3( 1.0, 0.0, 1.0 ) );
  float h = indHash3( i + vec3( 0.0, 1.0, 1.0 ) ), k = indHash3( i + vec3( 1.0, 1.0, 1.0 ) );
  float k1 = b - a, k2 = c - a, k3 = e - a;
  float k4 = a - b - c + d, k5 = a - c - e + h, k6 = a - b - e + g;
  float k7 = -a + b + c - d + e - g - h + k;
  float val = a + k1 * u.x + k2 * u.y + k3 * u.z + k4 * u.x * u.y + k5 * u.y * u.z + k6 * u.z * u.x + k7 * u.x * u.y * u.z;
  vec3 grad = du * vec3( k1 + k4 * u.y + k6 * u.z + k7 * u.y * u.z, k2 + k5 * u.z + k4 * u.x + k7 * u.z * u.x, k3 + k6 * u.x + k5 * u.y + k7 * u.x * u.y );
  return vec4( val, grad );
}

float indNoise3( vec3 p ) {
  return indVal3( p ) * 0.65 + indVal3( p * 2.07 + vec3( 17.3, 9.1, 23.7 ) ) * 0.35;
}
`;

const FRAG_SURFACE = /* glsl */ `
#include <metalnessmap_fragment>
vec3 indWNorm = length( vIndWNorm ) > 1e-6 ? normalize( vIndWNorm ) : vec3( 0.0, 1.0, 0.0 );
#ifdef DOUBLE_SIDED
  indWNorm *= ( gl_FrontFacing ? 1.0 : -1.0 );
#endif
float indPxFootprint = length( fwidth( vIndWPos ) );
float indFineFade = 1.0 - smoothstep( 0.09, 0.42, indPxFootprint );
float indBumpFade = 1.0 - smoothstep( 0.12, 0.48, indPxFootprint );
vec4 indCoarseG = indNoise3Grad( vIndWPos * 1.95 );
float indNCoarse = indCoarseG.x * 0.62 + indVal3( vIndWPos * 4.12 + vec3( 17.3, 9.1, 23.7 ) ) * 0.38;
vec4 indFineG = indNoise3Grad( vIndWPos * 8.2 );
float indNFineRaw = indFineG.x * 0.62 + indVal3( vIndWPos * 16.8 + vec3( 17.3, 9.1, 23.7 ) ) * 0.38;
float indNFine = mix( 0.5, indNFineRaw, indFineFade );
float indNStreak = indNoise3( vec3( vIndWPos.x * 5.2, vIndWPos.y * 1.05, vIndWPos.z * 5.2 ) );
float indEdgeFactor = clamp( clamp( length( fwidth( indWNorm ) ) * 1.25, 0.0, 1.0 ) * uIndEdgeWear, 0.0, 1.0 );
float indBumpAmp = 0.04;
if ( metalnessFactor > 0.45 ) {
  indBumpAmp = 0.22;
  float indBlend = indNCoarse * 0.48 + indNStreak * 0.34 + indNFine * 0.18;
  float indPatina = mix( 1.0, mix( 0.54, 1.42, indBlend ), uIndGrain );
  float indCrevice = mix( 1.0, mix( 0.78, 1.04, smoothstep( -0.75, 0.40, indWNorm.y ) ), uIndGrain );
  diffuseColor.rgb *= indPatina * indCrevice;
  // Subtle warm rust / oxidized-bronze micro-flecks in dark soot recesses
  float indRustMask = smoothstep( 0.58, 0.88, indNCoarse ) * ( 1.0 - smoothstep( 0.25, 0.75, indNStreak ) ) * uIndGrain;
  diffuseColor.rgb = mix( diffuseColor.rgb, diffuseColor.rgb * vec3( 1.22, 0.88, 0.68 ) + vec3( 0.016, 0.008, 0.003 ), indRustMask * 0.42 );
  // Bright burnished chamfer & rivet edge wear
  diffuseColor.rgb = mix( diffuseColor.rgb, diffuseColor.rgb * 1.65 + vec3( 0.072, 0.058, 0.036 ), indEdgeFactor * 0.62 );
  roughnessFactor = clamp(
    roughnessFactor + ( ( indNCoarse - 0.5 ) * 0.36 + ( indNStreak - 0.5 ) * 0.20 + ( indNFine - 0.5 ) * 0.14 ) * uIndGrain - indEdgeFactor * 0.20,
    0.14,
    0.90
  );
} else if ( roughnessFactor >= 0.50 ) {
  indBumpAmp = 0.28;
  float indMattePatina = mix( 1.0, mix( 0.58, 1.38, indNCoarse * 0.58 + indNFine * 0.42 ), uIndGrain );
  float indMatteCrevice = mix( 1.0, mix( 0.76, 1.08, smoothstep( -0.45, 0.65, indWNorm.y ) ), uIndGrain );
  diffuseColor.rgb *= indMattePatina * indMatteCrevice;
  float indLumaMask = smoothstep( 0.025, 0.10, dot( diffuseColor.rgb, vec3( 0.333 ) ) );
  diffuseColor.rgb += vec3( 0.024, 0.034, 0.010 ) * indLumaMask * smoothstep( 0.28, 0.82, indWNorm.y ) * smoothstep( 0.42, 0.82, indNCoarse ) * uIndGrain;
  roughnessFactor = clamp( roughnessFactor + ( indNFine - 0.5 ) * 0.24 * uIndGrain, 0.46, 0.96 );
} else {
  indBumpAmp = 0.045;
  float indGlaze = mix( 1.0, mix( 0.82, 1.14, indNFine * 0.65 + indNCoarse * 0.35 ), uIndGrain );
  diffuseColor.rgb *= indGlaze * ( 1.0 - indEdgeFactor * 0.26 );
  roughnessFactor = clamp( roughnessFactor + ( indNFine - 0.5 ) * 0.10 * uIndGrain + indEdgeFactor * 0.10, 0.08, 0.52 );
}
`;

const FRAG_BUMP = /* glsl */ `
#include <normal_fragment_maps>
vec3 indGradW = indCoarseG.yzw * 0.42 + indFineG.yzw * 0.58 * indFineFade;
vec3 indBumpTangentW = indGradW - indWNorm * dot( indGradW, indWNorm );
vec3 indBumpView = mat3( viewMatrix ) * indBumpTangentW;
normal = normalize( normal - indBumpView * ( indBumpAmp * uIndNormalBump * indBumpFade ) );
`;

const FRAG_EMISSIVE = /* glsl */ `
#include <emissivemap_fragment>
float indUnderMask = ( 1.0 - smoothstep( -0.85, 0.30, indWNorm.y ) ) * ( 1.0 - smoothstep( -16.0, 30.0, vIndWPos.y ) );
totalEmissiveRadiance += vec3( 0.20, 0.048, 0.012 ) * indUnderMask * mix( 0.80, 1.20, indNCoarse ) * uIndAbyssBounce;
`;

function patchShaderSource(shader: WebGLProgramParametersWithUniforms, opts: Required<IndustrialSurfaceOptions>): void {
  shader.uniforms.uIndGrain = { value: opts.grainStrength };
  shader.uniforms.uIndEdgeWear = { value: opts.edgeWear };
  shader.uniforms.uIndAbyssBounce = { value: opts.abyssBounce };
  shader.uniforms.uIndNormalBump = { value: opts.normalBump };

  shader.vertexShader = shader.vertexShader
    .replace("#include <common>", VERT_PARS)
    .replace("#include <defaultnormal_vertex>", VERT_NORMAL)
    .replace("#include <worldpos_vertex>", VERT_WORLDPOS);

  shader.fragmentShader = shader.fragmentShader
    .replace("#include <common>", FRAG_PARS)
    .replace("#include <metalnessmap_fragment>", FRAG_SURFACE)
    .replace("#include <normal_fragment_maps>", FRAG_BUMP)
    .replace("#include <emissivemap_fragment>", FRAG_EMISSIVE);
}

/**
 * Patch a `MeshStandardMaterial` in place with world-space triplanar industrial
 * PBR detail (idempotent via `mat.userData.industrialSurfacePatched`).
 */
export function applyIndustrialSurfaceShader(
  mat: MeshStandardMaterial,
  options?: IndustrialSurfaceOptions,
): MeshStandardMaterial {
  if (mat.userData[PATCH_FLAG] === true) return mat;

  const resolved: Required<IndustrialSurfaceOptions> = {
    grainStrength: options?.grainStrength ?? 1.0,
    edgeWear: options?.edgeWear ?? 1.0,
    abyssBounce: options?.abyssBounce ?? 1.0,
    normalBump: options?.normalBump ?? 1.0,
  };

  const hasPriorCompile = mat.onBeforeCompile !== Material.prototype.onBeforeCompile;
  const prevCompile = hasPriorCompile ? mat.onBeforeCompile : null;
  const prevKey = hasPriorCompile ? mat.customProgramCacheKey.bind(mat) : null;

  mat.userData[PATCH_FLAG] = true;
  mat.customProgramCacheKey = () => (prevKey ? `${prevKey()}|${CACHE_KEY}` : CACHE_KEY);
  mat.onBeforeCompile = (shader, renderer) => {
    prevCompile?.call(mat, shader, renderer);
    patchShaderSource(shader, resolved);
  };
  mat.needsUpdate = true;
  return mat;
}
