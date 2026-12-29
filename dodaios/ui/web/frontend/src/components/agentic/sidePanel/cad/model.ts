import type { Timeline } from "@/components/agentchat/reduce";

export type Program = { entry: string; files: Record<string, string> };
export type Control = { value: number; min: number; max: number; label: string };
export type Model = {
  design: { parts: { id: string; color: string }[]; controls: Record<string, Control> };
  meshes: { vertices: number[][]; faces: number[][] }[];
  stl: ArrayBuffer;
};

export const sample = `partdown 2
part "Flange" {
  color "#649fc9"
  param gauge: length = 8 in 4..18 "Thickness"
  param bore: length = 32 in 14..40 "Bore"
  param bolts: integer = 8 in 4..12 "Holes"
  sketch blank on xy {
    outline = circle(d: 80)
  }
  body = extrude(blank, gauge)
  center = hole(body.top, at: [0,0], d: bore)
  bolt = hole(body.top, at: [30,0], d: 6)
  ring = circular_pattern(bolt, count: bolts, center: [0,0])
}`;

export function readProgram(text: string): Program | null {
  if (text.length > 262144) return null;
  const files: Record<string, string> = {};
  let entry = "";
  for (const match of text.matchAll(/^`{3}partdown(?:[ \t]+([\w-]+\.(?:part|asm)))?[ \t]*\r?\n([\s\S]*?)^`{3}[ \t]*\r?$/gim)) {
    const name = match[1] || "model.part";
    if (name in files) return null;
    entry ||= name;
    files[name] = match[2].trim();
  }
  return entry ? { entry, files } : null;
}

export function revisions(timeline: Timeline) {
  const versions: { id: string; program: Program }[] = [];
  for (const turn of timeline.items) {
    if (turn.type !== "turn" || turn.status !== "done") continue;
    const text = turn.blocks.flatMap(b => b.kind === "text" && !b.phase && !b.id.startsWith("steer-") ? [b.text] : []).join("\n");
    if (!/partdown/i.test(text)) continue;
    const program = readProgram(text);
    if (program) versions.push({ id: turn.id, program });
  }
  return versions;
}

function invoke(wasm: WebAssembly.Instance, request: unknown, mode: "model" | "stl" | "stress") {
  const api = wasm.exports as unknown as {
    memory: WebAssembly.Memory; reserve_input(n: number): number; execute(binary: number): number; stress_v1(): number;
    result_ptr(): number; result_len(): number;
  };
  const input = new TextEncoder().encode(JSON.stringify(request));
  if (input.length > 131072) throw Error("size");
  const ptr = api.reserve_input(input.length);
  new Uint8Array(api.memory.buffer, ptr, input.length).set(input);
  const ok = mode === "stress" ? api.stress_v1() : api.execute(Number(mode === "stl"));
  const len = api.result_len();
  if (len > 24 * 1024 * 1024) throw Error("size");
  const bytes = new Uint8Array(api.memory.buffer, api.result_ptr(), len);
  if (!ok) throw Error(new TextDecoder().decode(bytes.subarray(0, 240)));
  return bytes.slice();
}

export function compile(wasm: WebAssembly.Instance, program: Program, params: Record<string, number>): Model {
  if (Object.keys(program.files).length > 48) throw Error("size");
  const request = { ...program, params };
  const result = JSON.parse(new TextDecoder().decode(invoke(wasm, request, "model")));
  if (!result.complete || !result.meshes?.length || result.meshes.some((m: Model["meshes"][number]) => !m.faces.length)) throw Error("incomplete");
  return { design: result.design, meshes: result.meshes, stl: invoke(wasm, request, "stl").buffer };
}

export function stress(wasm: WebAssembly.Instance, program: Program, params: Record<string, number>, force: number) {
  if (!program.entry.endsWith(".part") || !(force > 0 && force <= 10000)) throw Error("load");
  const test = `partdown 2
test "Load" {
  use body = part("${program.entry}")
  stress body fixed -X load -Z ${force} N Steel
}`;
  const input = { files: { ...program.files, "load.test": test }, entry: "load.test", params };
  const result = JSON.parse(new TextDecoder().decode(invoke(wasm, { input }, "stress")));
  if (!result.complete || !Number.isFinite(result.stressMPa) || !Number.isFinite(result.displacementMm)) throw Error("unknown");
  return { stress: result.stressMPa as number, displacement: result.displacementMm as number };
}
