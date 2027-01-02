import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { PetFigure } from "@/components/pets/PetFigure";
import {
  BUILTIN_SHADER_PETS,
  BUILTIN_SHADER_PRESETS,
  MAX_SHADER_BYTES,
  PET_STATE_INDEX,
  getBuiltinShaderPet,
  resolveShaderPetSource,
  validateShaderFilename,
  validateShaderSource,
} from "@/components/pets/shaderPetRegistry";
import { PET_STATES } from "@/lib/petStates";
import { isShaderPet, type ShaderPet } from "@/lib/petsApi";

afterEach(() => {
  cleanup();
});

describe("shaderPetRegistry & validation", () => {
  it("ships all three built-in procedural fragment shaders with required uniforms", () => {
    expect(BUILTIN_SHADER_PRESETS.map((p) => p.filename)).toEqual([
      "wisp_swarm.frag",
      "mandelbulb.frag",
      "mirror_fold.frag",
    ]);
    expect(BUILTIN_SHADER_PETS).toHaveLength(3);

    for (const preset of BUILTIN_SHADER_PRESETS) {
      const res = validateShaderSource(preset.source);
      expect(res.ok, `${preset.filename} must validate`).toBe(true);
      expect(preset.source).toContain("uniform float u_time;");
      expect(preset.source).toContain("uniform vec2 u_resolution;");
      expect(preset.source).toContain("uniform float u_voice;");
      expect(preset.source).toContain("uniform float u_state;");
      expect(preset.source).toContain("gl_FragColor");
    }
  });

  it("maps every PetState to a numeric u_state index", () => {
    for (const state of PET_STATES) {
      expect(typeof PET_STATE_INDEX[state]).toBe("number");
    }
  });

  it("validates .frag and .glsl filenames and rejects unsafe names", () => {
    expect(validateShaderFilename("aurora.frag").ok).toBe(true);
    expect(validateShaderFilename("crystal_orb.glsl").ok).toBe(true);
    expect(validateShaderFilename("../escape.frag").ok).toBe(false);
    expect(validateShaderFilename("nested/file.frag").ok).toBe(false);
    expect(validateShaderFilename("script.js").ok).toBe(false);
    expect(validateShaderFilename("").ok).toBe(false);
  });

  it("validates shader source size, directives, loops, entry point, and precision", () => {
    const minimal = "void main() { gl_FragColor = vec4(1.0); }";
    const ok = validateShaderSource(minimal);
    expect(ok.ok).toBe(true);
    if (ok.ok) {
      expect(ok.value).toContain("precision mediump float;");
    }

    expect(validateShaderSource("").ok).toBe(false);
    expect(validateShaderSource("#include <evil.glsl>\nvoid main(){gl_FragColor=vec4(1.0);}").ok).toBe(false);
    expect(validateShaderSource("void main(){ while(true){} gl_FragColor=vec4(1.0); }").ok).toBe(false);
    expect(validateShaderSource("void main(){ gl_FragColor=vec4(1.0); ").ok).toBe(false);
    expect(validateShaderSource("void helper(){ gl_FragColor=vec4(1.0); }").ok).toBe(false);
    expect(validateShaderSource("void main(){ float x = 1.0; }").ok).toBe(false);

    const oversized = `void main() { /* ${"a".repeat(MAX_SHADER_BYTES + 16)} */ gl_FragColor = vec4(1.0); }`;
    expect(validateShaderSource(oversized).ok).toBe(false);
  });

  it("resolves built-in shader pets by id or preset", () => {
    const pet = getBuiltinShaderPet("wisp_swarm");
    expect(pet).not.toBeNull();
    expect(isShaderPet(pet)).toBe(true);
    if (pet) {
      const src = resolveShaderPetSource(pet);
      expect(src).toContain("wisp");
    }
  });
});

describe("ShaderPetCanvas & PetFigure integration", () => {
  it("renders a shader pet through PetFigure with graceful fallback in jsdom", () => {
    const pet = getBuiltinShaderPet("mandelbulb") as ShaderPet;
    render(<PetFigure pet={pet} state="thinking" size={64} label="Mandelbulb: Thinking" />);

    const host = screen.getByTestId("pet-shader");
    expect(host.getAttribute("data-pet-id")).toBe("shader-mandelbulb");
    expect(host.getAttribute("data-state")).toBe("thinking");
    expect(host.getAttribute("aria-label")).toBe("Mandelbulb: Thinking");
    // jsdom has no WebGLRenderingContext -> clean fallback orb renders without throwing.
    expect(host.getAttribute("data-renderer")).toBe("fallback");
    expect(screen.getByTestId("pet-shader-fallback")).toBeTruthy();
  });

  it("falls back cleanly when a shader pet has invalid source", () => {
    const broken: ShaderPet = {
      id: "u1234567890abcdef",
      name: "Broken Shader",
      description: "Invalid",
      builtin: false,
      kind: "shader",
      frame_size: 0,
      animations: {},
      sheet_url: "",
      shader: { source: "#include <forbidden.glsl>" },
    };
    render(<PetFigure pet={broken} state="idle" size={48} />);
    expect(screen.getByTestId("pet-shader").getAttribute("data-renderer")).toBe("fallback");
  });
});
