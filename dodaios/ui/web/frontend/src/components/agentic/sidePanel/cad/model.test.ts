import wasmUrl from "./open-partdown.wasm?url&inline";
import { describe, expect, it } from "vitest";
import { compile, readProgram, sample, stress } from "./model";

const binary = Uint8Array.from(atob(wasmUrl.split(",")[1]), c => c.charCodeAt(0));
const module = new WebAssembly.Module(binary);
const program = { entry: "model.part", files: { "model.part": sample } };

describe("local 3D models", () => {
  it("accepts complete virtual source files and never imports host functions", () => {
    expect(WebAssembly.Module.imports(module)).toEqual([]);
    const fence = "```";
    const reply = fence + "partdown\n" + sample + "\n" + fence;
    expect(readProgram(reply)).toEqual(program);
    expect(readProgram(reply.slice(0, -1))).toBeNull();
    expect(readProgram(reply.replace("partdown\n", "partdown ../bad.part\n"))).toBeNull();
    expect(readProgram(reply + "\n" + reply)).toBeNull();
  });

  it("rebuilds a printable flange and estimates its deflection under load", () => {
    const wasm = new WebAssembly.Instance(module);
    const result = compile(wasm, program, { gauge: 12, bolts: 6 });
    expect(result.design.controls.gauge.value).toBe(12);
    expect(result.stl.byteLength).toBe(84 + 50 * result.meshes[0].faces.length);
    const first = stress(wasm, program, {}, 10);
    expect(first.displacement).toBeGreaterThan(0);
    expect(stress(wasm, program, {}, 20).displacement).toBeCloseTo(first.displacement * 2, 5);
    expect(stress(wasm, program, { gauge: 12 }, 10).displacement).toBeLessThan(first.displacement);
  });

  it("rejects invalid geometry instead of returning an old mesh", () => {
    const wasm = new WebAssembly.Instance(module);
    expect(() => compile(wasm, program, { gauge: -2 })).toThrow();
    expect(() => compile(wasm, { ...program, files: { "model.part": "invalid" } }, {})).toThrow();
  });
});
