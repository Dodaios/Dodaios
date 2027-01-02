import { describe, expect, it } from "vitest";

import { clipFor, framingStyle, resolveMotionPlan } from "@/lib/petMotion";
import { PET_STATES } from "@/lib/petStates";
import type { PetMotionClip, PetMotionPack } from "@/lib/petsApi";

/**
 * Two unrelated synthetic packs (spec AC-04): different file names, lengths,
 * framings and states left out. Neither depicts anyone.
 */
function clip(url: string, extra: Partial<PetMotionClip> = {}): PetMotionClip {
  return { clip: url, url, loop: true, max_ms: null, from: "idle", focal: [0.5, 0.5], zoom: 1, ...extra };
}

/** Every state resolved by the backend, as `GET /api/pets` sends it. */
const FULL: PetMotionPack = {
  poster_url: "/p/full/poster.png",
  frame: "circle",
  min_motion_px: 32,
  focal: [0.5, 0.4],
  zoom: 1.2,
  states: Object.fromEntries(
    PET_STATES.map((state) => [
      state,
      state === "success"
        ? clip("/p/full/cheer.webm", { loop: false, max_ms: 2500, from: "success" })
        : clip(`/p/full/${state}.mp4`, { from: state, zoom: 2, focal: [0.3, 0.2] }),
    ]),
  ),
};

/** A hand-made answer that leaves states out: the client walks the chain itself. */
const SPARSE: PetMotionPack = {
  poster_url: "/p/sparse/still.png",
  frame: "square",
  min_motion_px: 0,
  focal: [0.5, 0.5],
  zoom: 1,
  states: {
    idle: clip("/p/sparse/a.webm"),
    thinking: clip("/p/sparse/b.mp4", { from: "thinking" }),
  },
};

describe("clipFor", () => {
  it("walks the fallback chain to idle when a state is missing", () => {
    expect(clipFor(SPARSE, "working")?.url).toBe("/p/sparse/b.mp4"); // working -> thinking
    expect(clipFor(SPARSE, "searching")?.url).toBe("/p/sparse/b.mp4"); // -> working -> thinking
    expect(clipFor(SPARSE, "talking")?.url).toBe("/p/sparse/a.webm"); // -> listening -> idle
  });

  it("has no clip for a pack without idle", () => {
    expect(clipFor({ ...SPARSE, states: {} }, "talking")).toBeNull();
  });
});

describe("resolveMotionPlan", () => {
  it("plays the state's clip with its own framing", () => {
    const plan = resolveMotionPlan(FULL, "working", { px: 48, reduced: false });
    expect(plan).toMatchObject({ kind: "clip", url: "/p/full/working.mp4", loop: true, maxMs: null });
    expect(plan.framing).toEqual({ focal: [0.3, 0.2], zoom: 2 });
  });

  it("caps a one-shot clip", () => {
    const plan = resolveMotionPlan(FULL, "success", { px: 48, reduced: false });
    expect(plan).toMatchObject({ kind: "clip", loop: false, maxMs: 2500 });
  });

  it("the same states resolve on an unrelated pack without code changes", () => {
    for (const state of PET_STATES) {
      expect(resolveMotionPlan(FULL, state, { px: 96, reduced: false }).kind).toBe("clip");
      expect(resolveMotionPlan(SPARSE, state, { px: 96, reduced: false }).kind).toBe("clip");
    }
  });

  it("shows the poster under reduced motion, before anything else", () => {
    const plan = resolveMotionPlan(FULL, "talking", { px: 96, reduced: true });
    expect(plan).toMatchObject({ kind: "poster", reason: "reduced-motion", posterUrl: "/p/full/poster.png" });
    expect(plan.framing).toEqual({ focal: [0.5, 0.4], zoom: 1.2 });
  });

  it("keeps small marks still below the pack's threshold", () => {
    expect(resolveMotionPlan(FULL, "idle", { px: 20, reduced: false })).toMatchObject({
      kind: "poster",
      reason: "compact",
    });
    // A pack may ask to move at every size.
    expect(resolveMotionPlan(SPARSE, "idle", { px: 20, reduced: false }).kind).toBe("clip");
  });

  it("falls back to the poster for a clip that failed", () => {
    const failed = new Set(["/p/full/idle.mp4"]);
    expect(resolveMotionPlan(FULL, "idle", { px: 48, reduced: false, failed })).toMatchObject({
      kind: "poster",
      reason: "failed",
    });
    expect(resolveMotionPlan(FULL, "listening", { px: 48, reduced: false, failed }).kind).toBe("clip");
  });

  it("shows the poster when nothing resolves", () => {
    expect(resolveMotionPlan({ ...SPARSE, states: {} }, "idle", { px: 48, reduced: false })).toMatchObject({
      kind: "poster",
      reason: "no-clip",
    });
  });

  it("clamps framing values a hand-made answer got wrong", () => {
    const odd = { ...SPARSE, states: { idle: clip("/x.mp4", { zoom: 99, focal: [-1, 7] }) } };
    expect(resolveMotionPlan(odd, "idle", { px: 48, reduced: false }).framing).toEqual({
      focal: [0, 1],
      zoom: 4,
    });
  });
});

describe("framingStyle", () => {
  it("keeps the focal point in view and zooms around it", () => {
    expect(framingStyle({ focal: [0.3, 0.25], zoom: 2 })).toEqual({
      objectPosition: "30% 25%",
      transformOrigin: "30% 25%",
      transform: "scale(2)",
    });
    expect(framingStyle({ focal: [0.5, 0.5], zoom: 1 }).transform).toBeUndefined();
  });
});
