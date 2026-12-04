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
const CACHE_KEY = "industrial-pbr-v2";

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
`;

const FRAG_SURFACE = /* glsl */ `
#include <metalnessmap_fragment>
vec3 indWNorm = length( vIndWNorm ) > 1e-6 ? normalize( vIndWNorm ) : vec3( 0.0, 1.0, 0.0 );
#ifdef DOUBLE_SIDED
  indWNorm *= ( gl_FrontFacing ? 1.0 : -1.0 );
#endif
float indPxFootprint = length( fwidth( vIndWPos ) );
float indBrushFade = 1.0 - smoothstep( 0.08, 0.36, indPxFootprint );
float indPitFade = 1.0 - smoothstep( 0.025, 0.16, indPxFootprint );
float indBumpFade = 1.0 - smoothstep( 0.06, 0.30, indPxFootprint );

// Medium anisotropic directional brushed grain / vertical oil streaks (5.5 m^-1, zero blotches)
vec3 indBrushScale = mix( vec3( 5.5, 1.85, 5.5 ), vec3( 5.5, 5.5, 1.85 ), smoothstep( 0.55, 0.85, abs( indWNorm.y ) ) );
vec3 indBrushCoord = vIndWPos * indBrushScale;
vec4 indBrushG = indNoise3Grad( indBrushCoord );
float indNBrushRaw = indBrushG.x * 0.64 + indVal3( indBrushCoord * 2.13 + vec3( 11.7, 5.3, 19.1 ) ) * 0.36;
float indNBrush = mix( 0.5, indNBrushRaw, indBrushFade );

// Fine cast-iron micro-pitting & forged grain (18.0 m^-1, fwidth-antialiased)
vec4 indPitG = indNoise3Grad( vIndWPos * 18.0 );
float indNPitRaw = indPitG.x * 0.62 + indVal3( vIndWPos * 35.0 + vec3( 17.3, 9.1, 23.7 ) ) * 0.38;
float indNPit = mix( 0.5, indNPitRaw, indPitFade );

// Gentle broad oil-film / foundry soot drift (used primarily for roughness contrast)
float indNFilm = indVal3( vIndWPos * 3.1 + vec3( 4.3, 8.7, 2.9 ) );
float indEdgeFactor = clamp( clamp( length( fwidth( indWNorm ) ) * 1.15, 0.0, 1.0 ) * uIndEdgeWear, 0.0, 1.0 );
float indBumpAmp = 0.02;

if ( metalnessFactor > 0.45 ) {
  indBumpAmp = 0.075;
  float indGrainMix = indNBrush * 0.55 + indNPit * 0.30 + indNFilm * 0.15;
  float indPatina = mix( 1.0, mix( 0.84, 1.14, indGrainMix ), uIndGrain );
  float indSootGrad = mix( 1.0, mix( 0.90, 1.03, smoothstep( -0.70, 0.45, indWNorm.y ) ), uIndGrain );
  diffuseColor.rgb *= indPatina * indSootGrad;
  // Crisp subtle metallic chamfer & rivet edge highlight
  diffuseColor.rgb = mix( diffuseColor.rgb, diffuseColor.rgb * 1.32 + vec3( 0.030, 0.027, 0.023 ), indEdgeFactor * 0.35 );
  // High-contrast roughness variation (+/- 0.22 oiled streaks vs foundry soot) & burnished chamfer (-0.16)
  float indRoughShift = ( ( indNBrush - 0.5 ) * 0.24 + ( indNPit - 0.5 ) * 0.12 + ( indNFilm - 0.5 ) * 0.08 ) * uIndGrain;
  roughnessFactor = clamp( roughnessFactor + indRoughShift - indEdgeFactor * 0.16, 0.14, 0.88 );
} else if ( roughnessFactor >= 0.50 ) {
  indBumpAmp = 0.11;
  float indMattePatina = mix( 1.0, mix( 0.84, 1.14, indNBrush * 0.45 + indNPit * 0.40 + indNFilm * 0.15 ), uIndGrain );
  float indMatteShade = mix( 1.0, mix( 0.90, 1.04, smoothstep( -0.45, 0.65, indWNorm.y ) ), uIndGrain );
  diffuseColor.rgb *= indMattePatina * indMatteShade;
  roughnessFactor = clamp( roughnessFactor + ( ( indNPit - 0.5 ) * 0.18 + ( indNFilm - 0.5 ) * 0.10 ) * uIndGrain, 0.50, 0.96 );
} else {
  indBumpAmp = 0.02;
  float indGlaze = mix( 1.0, mix( 0.93, 1.05, indNPit * 0.65 + indNBrush * 0.35 ), uIndGrain );
  diffuseColor.rgb *= indGlaze * ( 1.0 - indEdgeFactor * 0.12 );
  roughnessFactor = clamp( roughnessFactor + ( indNPit - 0.5 ) * 0.06 * uIndGrain + indEdgeFactor * 0.06, 0.08, 0.46 );
}
`;

const FRAG_BUMP = /* glsl */ `
#include <normal_fragment_maps>
vec3 indGradW = indBrushG.yzw * ( 0.42 * indBrushFade ) + indPitG.yzw * ( 0.58 * indPitFade );
vec3 indBumpTangentW = indGradW - indWNorm * dot( indGradW, indWNorm );
vec3 indBumpView = mat3( viewMatrix ) * indBumpTangentW;
normal = normalize( normal - indBumpView * ( indBumpAmp * uIndNormalBump * indBumpFade ) );
`;

const FRAG_EMISSIVE = /* glsl */ `
#include <emissivemap_fragment>
float indUnderMask = ( 1.0 - smoothstep( -0.85, 0.25, indWNorm.y ) ) * ( 1.0 - smoothstep( -16.0, 28.0, vIndWPos.y ) );
totalEmissiveRadiance += vec3( 0.10, 0.024, 0.006 ) * indUnderMask * mix( 0.88, 1.12, indNFilm ) * uIndAbyssBounce;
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
