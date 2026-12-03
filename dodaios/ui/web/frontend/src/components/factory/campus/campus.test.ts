import { PerspectiveCamera, Scene } from "three";
import { describe, expect, it } from "vitest";

import type { FactoryOrder } from "../data/orders";
import { createCampusActors } from "./agents";
import { CAMERA_BOUNDS, DISTRICT_ORDER, DISTRICTS } from "./contracts";
import { buildCampusWorld } from "./districts";
import { createCampusMaterials } from "./materials";
import { CampusSimulation } from "./simulation";
import { auditCameraFrustum, auditDistrictLayout, auditSceneGraph } from "./verify";

function makeOrder(overrides: Partial<FactoryOrder>): FactoryOrder {
  return {
    session_id: "s-1",
    code: "ord001",
    title: "Build the campus",
    provider: "p",
    agent: "codex",
    agent_label: "Builder One",
    model: "",
    folder: "f",
    started_by: "",
    running: true,
    updated_ms: 1000,
    order: { turn_id: "t1", number: 1, text: "Build the campus", started_ms: 1000 },
    state: "working",
    waiting_on: [],
    question: null,
    revisions: 0,
    files: 0,
    revision: null,
    lineage: [],
    changed: [],
    check: null,
    checks: 0,
    artifacts: [],
    finished: null,
    seq: 1,
    ...overrides,
  };
}

describe("Agent Factory 2.0 Campus layout & zero-flicker verification gates", () => {
  it("places all six districts with non-overlapping clearance", () => {
    expect(DISTRICT_ORDER).toHaveLength(6);
    expect(auditDistrictLayout()).toEqual([]);
  });

  it("enforces tight camera frustum precision to prevent depth-buffer Z-fighting", () => {
    const cam = new PerspectiveCamera(CAMERA_BOUNDS.fov, 16 / 9, CAMERA_BOUNDS.near, CAMERA_BOUNDS.far);
    expect(auditCameraFrustum(cam)).toEqual([]);
  });

  it("passes static scene-graph geometry, coplanar Z-fighting, and budget audit", () => {
    const materials = createCampusMaterials(128);
    const world = buildCampusWorld(materials);
    const actors = createCampusActors(materials);
    const sim = new CampusSimulation();
    sim.setOrders([
      makeOrder({ session_id: "s-code", code: "c01", state: "working", revisions: 3, files: 2 }),
      makeOrder({
        session_id: "s-qa",
        code: "q02",
        state: "working",
        revisions: 2,
        check: { id: "chk1", command: "pytest", kind: "test", passed: true, summary: "12 passed", at_ms: 2000, revision: 2 },
      }),
      makeOrder({
        session_id: "s-ask",
        code: "a03",
        state: "question",
        question: { id: "q1", kind: "question", asked_ms: 2000, tool: "", summary: "Pick one", prompts: [] },
      }),
      makeOrder({ session_id: "s-done", code: "d04", state: "delivered", running: false, revisions: 4 }),
    ]);

    const state = sim.step(1.5, false);
    world.update(1.5, state, false);
    actors.update(1.5, state, false, "s-code");

    const scene = new Scene();
    scene.add(world.group, actors.group);

    const report = auditSceneGraph(scene);
    expect(report.coplanarCollisions).toBe(0);
    expect(report.issues.filter((i) => i.severity === "error")).toEqual([]);
    expect(report.ok).toBe(true);
    expect(world.interactiveMeshes.length).toBeGreaterThanOrEqual(6);
    expect(actors.interactiveMeshes.length).toBeGreaterThanOrEqual(4);

    actors.dispose();
    world.dispose();
    materials.dispose();
  });
});

describe("Agent Factory 2.0 deterministic headless simulation", () => {
  it("routes orders to distinct purpose-built districts based on real backend state", () => {
    const sim = new CampusSimulation();
    sim.setOrders([
      makeOrder({ session_id: "s-plan", code: "p01", state: "working", revisions: 0, files: 0 }),
      makeOrder({ session_id: "s-forge", code: "f02", state: "working", revisions: 4, files: 3 }),
      makeOrder({
        session_id: "s-qa",
        code: "t03",
        state: "working",
        revisions: 2,
        check: { id: "c1", command: "vitest", kind: "test", passed: true, summary: "ok", at_ms: 2000, revision: 2 },
      }),
      makeOrder({
        session_id: "s-ask",
        code: "k04",
        state: "question",
        question: { id: "q1", kind: "approval", asked_ms: 2000, tool: "bash", summary: "Run build", prompts: [] },
      }),
      makeOrder({ session_id: "s-ship", code: "d05", state: "delivered", running: false, revisions: 2 }),
      makeOrder({ session_id: "s-idle", code: "i06", state: "idle", running: false }),
    ]);

    // Step simulation long enough for all agents to reach their target districts.
    let latest = sim.step(0.1, false);
    for (let i = 0; i < 200; i += 1) {
      latest = sim.step(0.1, false);
    }

    const byId = new Map(latest.agents.map((a) => [a.sessionId, a]));
    expect(byId.get("s-plan")?.targetDistrict).toBe("studio");
    expect(byId.get("s-forge")?.targetDistrict).toBe("foundry");
    expect(byId.get("s-qa")?.targetDistrict).toBe("arena");
    expect(byId.get("s-ask")?.targetDistrict).toBe("dock");
    expect(byId.get("s-ship")?.targetDistrict).toBe("dock");
    expect(byId.get("s-idle")?.targetDistrict).toBe("spire");

    expect(latest.approvalBeaconIntensity).toBeGreaterThan(0.5);
    expect(latest.approvalSessionId).toBe("s-ask");
    expect(latest.drones.some((d) => d.active)).toBe(true);
    expect(latest.qaPillars.find((p) => p.kind === "test")?.status).toBe("passed");
    expect(DISTRICTS[byId.get("s-forge")!.targetDistrict].id).toBe("foundry");
  });

  it("deploys sub-agent drones when orders run with subagents", () => {
    const sim = new CampusSimulation();
    sim.setOrders([
      makeOrder({
        session_id: "s-sub",
        code: "sub1",
        state: "working",
        revisions: 2,
        revision: {
          id: "r2",
          number: 2,
          call_id: "c2",
          tool: "Edit",
          input: {},
          path: "src/app.ts",
          at_ms: 2000,
          by_subagent: true,
        },
      }),
    ]);

    let latest = sim.step(0.1, false);
    for (let i = 0; i < 60; i += 1) latest = sim.step(0.1, false);
    const activeDrones = latest.drones.filter((d) => d.active);
    expect(activeDrones.length).toBeGreaterThanOrEqual(2);
  });
});
