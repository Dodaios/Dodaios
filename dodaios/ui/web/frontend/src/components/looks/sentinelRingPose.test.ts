import { readFile } from "node:fs/promises";
import path from "node:path";
import vm from "node:vm";
import { beforeAll, describe, expect, it } from "vitest";

interface SentinelParams {
  size: { idle: number; speakQuiet: number; speakLoud: number };
  attackSeconds: number;
  releaseSeconds: number;
  listenSwellHz: number;
  listenSwellDepth: number;
  states: Record<string, { dim: number }>;
}

interface SentinelPoseApi {
  stateKey: (params: SentinelParams, state: string) => string;
  sizeTarget: (
    params: SentinelParams,
    state: string,
    output: number,
    t: number,
    reducedMotion: boolean,
  ) => number;
  smoothSize: (params: SentinelParams, current: number, target: number, dt: number) => number;
  clamp01: (value: unknown) => number;
}

async function loadSentinelPose(): Promise<{ params: SentinelParams; pose: SentinelPoseApi }> {
  const packDir = path.resolve(
    __dirname,
    "../../../../../../looks/builtin/sentinel-ring",
  );
  const sandbox: Record<string, unknown> = {};
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  vm.runInNewContext(await readFile(path.join(packDir, "params.js"), "utf-8"), sandbox);
  vm.runInNewContext(await readFile(path.join(packDir, "pose.js"), "utf-8"), sandbox);
  return {
    params: sandbox.SENTINEL_RING as SentinelParams,
    pose: sandbox.SentinelPose as SentinelPoseApi,
  };
}

describe("Sentinel Ring pose rules", () => {
  let params: SentinelParams;
  let pose: SentinelPoseApi;

  beforeAll(async () => {
    ({ params, pose } = await loadSentinelPose());
  });

  it("scales speaking size between speakQuiet and speakLoud by output level", () => {
    expect(pose.sizeTarget(params, "speaking", 0, 0, false)).toBeCloseTo(params.size.speakQuiet);
    expect(pose.sizeTarget(params, "speaking", 1, 0, false)).toBeCloseTo(params.size.speakLoud);
    expect(pose.sizeTarget(params, "speaking", 2, 0, false)).toBeCloseTo(params.size.speakLoud);
    expect(pose.sizeTarget(params, "speaking", -1, 0, false)).toBeCloseTo(params.size.speakQuiet);
  });

  it("swells during listening regardless of output level, and stays still under reduced motion", () => {
    const peakT = 1 / (4 * params.listenSwellHz);
    const a = pose.sizeTarget(params, "listening", 0, peakT, false);
    const b = pose.sizeTarget(params, "listening", 1, peakT, false);
    expect(a).toBeGreaterThan(params.size.idle);
    expect(a).toBeCloseTo(b);
    expect(pose.sizeTarget(params, "listening", 1, peakT, true)).toBeCloseTo(params.size.idle);
  });

  it("grows faster than it settles", () => {
    const grow = pose.smoothSize(params, 0.6, 1.0, 0.1) - 0.6;
    const settle = 1.0 - pose.smoothSize(params, 1.0, 0.6, 0.1);
    expect(grow).toBeGreaterThan(settle);
  });

  it("falls back to idle for unknown states and dims paused", () => {
    expect(pose.stateKey(params, "nonexistent")).toBe("idle");
    expect(pose.sizeTarget(params, "nonexistent", 1, 0.5, false)).toBeCloseTo(params.size.idle);
    expect(params.states.paused.dim).toBeLessThan(params.states.idle.dim);
  });
});
