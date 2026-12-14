/**
 * Fragment shader pet registry and safe `.frag`/`.glsl` source validation.
 *
 * Ships three original CC0 procedural WebGL 1 fragment shaders
 * (`wisp_swarm.frag`, `mandelbulb.frag`, `mirror_fold.frag`) and validates any
 * user-supplied `.frag` / `.glsl` source before it ever reaches WebGL.
 */
import wispSwarmFrag from "@/components/pets/shaders/wisp_swarm.frag?raw";
import mandelbulbFrag from "@/components/pets/shaders/mandelbulb.frag?raw";
import mirrorFoldFrag from "@/components/pets/shaders/mirror_fold.frag?raw";
import { PET_STATES, type PetState } from "@/lib/petStates";
import type { ShaderPet } from "@/lib/petsApi";

/** Hard size cap for a fragment shader pet source (64 KB). */
export const MAX_SHADER_BYTES = 64 * 1024;

/** Supported shader file extensions for user uploads. */
export const ALLOWED_SHADER_EXTENSIONS = [".frag", ".glsl"] as const;

/** Numeric `u_state` uniform value for each `PetState`. */
export const PET_STATE_INDEX: Readonly<Record<PetState, number>> = Object.fromEntries(
  PET_STATES.map((state, index) => [state, index]),
) as Record<PetState, number>;

export interface BuiltinShaderPreset {
  id: string;
  preset: string;
  name: string;
  description: string;
  filename: string;
  source: string;
}

export const BUILTIN_SHADER_PRESETS: readonly BuiltinShaderPreset[] = [
  {
    id: "shader-wisp-swarm",
    preset: "wisp_swarm",
    name: "Wisp Swarm",
    description: "Luminous orbital wisps that pulse with your voice and state.",
    filename: "wisp_swarm.frag",
    source: wispSwarmFrag,
  },
  {
    id: "shader-mandelbulb",
    preset: "mandelbulb",
    name: "Mandelbulb",
    description: "A raymarched fractal orb that shifts color and geometry live.",
    filename: "mandelbulb.frag",
    source: mandelbulbFrag,
  },
  {
    id: "shader-mirror-fold",
    preset: "mirror_fold",
    name: "Mirror Fold",
    description: "A kaleidoscopic crystalline prism reacting to voice and mood.",
    filename: "mirror_fold.frag",
    source: mirrorFoldFrag,
  },
] as const;

export const BUILTIN_SHADER_PETS: readonly ShaderPet[] = BUILTIN_SHADER_PRESETS.map((entry) => ({
  id: entry.id,
  name: entry.name,
  description: entry.description,
  builtin: true,
  kind: "shader",
  frame_size: 0,
  animations: {},
  sheet_url: "",
  shader: {
    preset: entry.preset,
    filename: entry.filename,
    source: entry.source,
  },
}));

export function getBuiltinShaderPreset(idOrPreset: string): BuiltinShaderPreset | null {
  const key = (idOrPreset || "").trim().toLowerCase();
  if (!key) return null;
  return (
    BUILTIN_SHADER_PRESETS.find(
      (item) => item.id === key || item.preset === key || item.filename === key,
    ) ?? null
  );
}

export function getBuiltinShaderPet(idOrPreset: string): ShaderPet | null {
  const preset = getBuiltinShaderPreset(idOrPreset);
  if (!preset) return null;
  return BUILTIN_SHADER_PETS.find((pet) => pet.id === preset.id) ?? null;
}

export function resolveShaderPetSource(pet: ShaderPet): string | null {
  if (typeof pet.shader.source === "string" && pet.shader.source.trim().length > 0) {
    return pet.shader.source;
  }
  if (pet.shader.preset) {
    return getBuiltinShaderPreset(pet.shader.preset)?.source ?? null;
  }
  return getBuiltinShaderPreset(pet.id)?.source ?? null;
}

export type ValidationResult<T = true> =
  | { ok: true; value: T }
  | { ok: false; error: string };

const SAFE_FILENAME_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
const FORBIDDEN_DIRECTIVE_RE = /^\s*#\s*(?:include|import|pragma|extension)\b/im;
const UNBOUNDED_WHILE_RE = /\bwhile\s*\(/;
const MAIN_FN_RE = /\bvoid\s+main\s*\(\s*(?:void)?\s*\)/;
const FRAG_COLOR_RE = /\bgl_FragColor\b/;
const PRECISION_RE = /\bprecision\s+(?:lowp|mediump|highp)\s+float\s*;/;
const UNSAFE_CONTROL_RE = /[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]/;

/** Validate a `.frag` or `.glsl` filename (no path traversal or unsupported extension). */
export function validateShaderFilename(filename: string): ValidationResult<string> {
  const trimmed = (filename || "").trim();
  if (!trimmed) {
    return { ok: false, error: "Shader filename is required." };
  }
  if (trimmed.includes("/") || trimmed.includes("\\") || trimmed.includes("..")) {
    return { ok: false, error: "Shader filename must not contain path separators." };
  }
  if (!SAFE_FILENAME_RE.test(trimmed)) {
    return { ok: false, error: "Shader filename contains unsupported characters." };
  }
  const lower = trimmed.toLowerCase();
  if (!ALLOWED_SHADER_EXTENSIONS.some((ext) => lower.endsWith(ext))) {
    return { ok: false, error: "Shader file must end with .frag or .glsl." };
  }
  return { ok: true, value: trimmed };
}

/**
 * Validate and normalize a WebGL 1 fragment shader source string.
 *
 * Enforces:
 * - UTF-8 byte length <= 64 KB
 * - No control characters or null bytes
 * - No external `#include` / `#import` / `#pragma` / `#extension` directives
 * - No `while (` loops (guards against GPU hangs)
 * - Balanced curly braces
 * - Presence of `void main()` and `gl_FragColor`
 */
export function validateShaderSource(source: string): ValidationResult<string> {
  if (typeof source !== "string" || source.trim().length === 0) {
    return { ok: false, error: "Shader source is empty." };
  }
  const bytes = new TextEncoder().encode(source).byteLength;
  if (bytes > MAX_SHADER_BYTES) {
    return {
      ok: false,
      error: `Shader source exceeds maximum size of ${MAX_SHADER_BYTES} bytes.`,
    };
  }
  if (UNSAFE_CONTROL_RE.test(source)) {
    return { ok: false, error: "Shader source contains invalid control characters." };
  }
  if (FORBIDDEN_DIRECTIVE_RE.test(source)) {
    return {
      ok: false,
      error: "Shader source must not use #include, #import, #pragma, or #extension directives.",
    };
  }
  if (UNBOUNDED_WHILE_RE.test(source)) {
    return {
      ok: false,
      error: "Shader source must use bounded for-loops instead of while-loops.",
    };
  }
  if (!MAIN_FN_RE.test(source)) {
    return { ok: false, error: "Shader source must define a void main() entry point." };
  }
  if (!FRAG_COLOR_RE.test(source)) {
    return { ok: false, error: "Shader source must write to gl_FragColor." };
  }
  let depth = 0;
  for (let i = 0; i < source.length; i += 1) {
    const ch = source[i];
    if (ch === "{") depth += 1;
    else if (ch === "}") {
      depth -= 1;
      if (depth < 0) {
        return { ok: false, error: "Shader source has unbalanced braces." };
      }
    }
  }
  if (depth !== 0) {
    return { ok: false, error: "Shader source has unbalanced braces." };
  }
  const normalized = PRECISION_RE.test(source)
    ? source
    : `precision mediump float;\n${source}`;
  return { ok: true, value: normalized };
}
