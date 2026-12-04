import { Box3 } from "three";
import { describe, expect, it } from "vitest";

import { buildMascot, buildPlainMascot, MASCOT_HEIGHT_M, type MascotSolid } from "./mascotGeometry";
import { MASCOT_SPECS, mascotSpecFor } from "./mascotSpecs";

/** Every built-in coding agent with a first-party geometric totem. */
const AGENTS = ["antigravity", "claude", "codex", "cursor", "deepseek-harness", "devin", "glm", "grok-build", "kimi", "opencode"];

function boundsOf(solid: MascotSolid): Box3 {
  const box = new Box3();
  for (const part of solid.parts) {
    part.geometry.computeBoundingBox();
    box.union(part.geometry.boundingBox!);
  }
  return box;
}

describe("mascot specs", () => {
  it("has a distinct first-party silhouette for every built-in agent, and returns null for unknown runners", () => {
    expect(Object.keys(MASCOT_SPECS).sort()).toEqual([...AGENTS].sort());
    const silhouettes = new Set(AGENTS.map((agent) => MASCOT_SPECS[agent].silhouette));
    expect(silhouettes.size).toBe(AGENTS.length);
    for (const agent of AGENTS) {
      expect(MASCOT_SPECS[agent].accent).toMatch(/^#[0-9a-f]{6}$/i);
      expect(MASCOT_SPECS[agent].trim).toMatch(/^#[0-9a-f]{6}$/i);
      expect(MASCOT_SPECS[agent].paint).toBe("flat");
    }
    expect(mascotSpecFor("my-own-cli")).toBeNull();
    expect(mascotSpecFor("")).toBeNull();
  });
});

describe("buildMascot", () => {
  it.each(AGENTS)("stands the %s geometric totem on the floor, centred, with 3D depth", (agent) => {
    const solid = buildMascot(MASCOT_SPECS[agent]);
    expect(solid.parts.length).toBeGreaterThan(1);
    const box = boundsOf(solid);
    expect(box.min.y).toBeCloseTo(0, 5);
    expect(box.max.y).toBeLessThanOrEqual(MASCOT_HEIGHT_M + 1e-6);
    expect(box.max.y).toBeGreaterThan(MASCOT_HEIGHT_M * 0.5);
    expect(box.min.x + box.max.x).toBeCloseTo(0, 5);
    // Genuine 3D solid, not a flat decal.
    expect(box.max.z - box.min.z).toBeGreaterThan(0.2);
    expect(solid.widthM).toBeCloseTo(box.max.x - box.min.x, 5);
    expect(solid.depthM).toBeCloseTo(box.max.z - box.min.z, 5);
    for (const part of solid.parts) {
      expect(part.geometry.getAttribute("position").count).toBeGreaterThan(0);
      expect(part.geometry.getAttribute("uv").count).toBe(part.geometry.getAttribute("position").count);
    }
  });

  it("builds the bot totem with twin dark eye markers inside its width", () => {
    const solid = buildMascot(MASCOT_SPECS.claude);
    const body = solid.parts.filter((part) => !part.eye);
    const eyes = solid.parts.filter((part) => part.eye);
    expect(body.length).toBeGreaterThanOrEqual(2);
    expect(body[0].fill?.toLowerCase()).toBe(MASCOT_SPECS.claude.accent.toLowerCase());
    expect(eyes).toHaveLength(2);
    const box = boundsOf({ ...solid, parts: body });
    const centres = eyes.map((eye) => {
      eye.geometry.computeBoundingBox();
      const bounds = eye.geometry.boundingBox!;
      expect(bounds.min.y).toBeGreaterThan(box.min.y);
      expect(bounds.max.y).toBeLessThan(box.max.y);
      return (bounds.min.x + bounds.max.x) / 2;
    });
    expect(Math.min(...centres)).toBeLessThan(0);
    expect(Math.max(...centres)).toBeGreaterThan(0);
  });

  it("gives an unlisted agent a plain block that stands on the floor", () => {
    const box = boundsOf(buildPlainMascot());
    expect(box.min.y).toBeCloseTo(0, 5);
    expect(box.max.y).toBeLessThan(MASCOT_HEIGHT_M);
  });
});
