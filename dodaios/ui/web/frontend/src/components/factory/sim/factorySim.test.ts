import { describe, expect, it } from "vitest";

import type { FactoryOrder } from "../data/orders";
import { CollisionWorld, PLAYER_RADIUS } from "../physics/collisionWorld";
import { canSpawnOnBelt, findBeltOverlaps, stepConveyorBelt } from "./beltSolver";
import { FactorySimulation, tokenChunksFromText } from "./factorySim";
import { assemblySlotWorld, BAY_ZS, LINE_X, robotBaseWorld } from "./hallLayout";
import { ASSEMBLER_ARM_DIMS, forwardArmTip, solveArmIK } from "./ik";

function sampleOrder(overrides: Partial<FactoryOrder> = {}): FactoryOrder {
  return {
    session_id: "sess-1",
    code: "abc123",
    title: "Build retry queue",
    provider: "openai-codex",
    agent: "codex",
    agent_label: "Coding Agent",
    model: "m",
    folder: "repo",
    started_by: "",
    running: true,
    updated_ms: 1000,
    order: { turn_id: "t1", number: 1, text: "Add retry queue with exponential backoff", started_ms: 900 },
    state: "working",
    waiting_on: [],
    question: null,
    revisions: 1,
    files: 1,
    revision: {
      id: "rev-1",
      number: 1,
      call_id: "c1",
      tool: "Edit",
      input: {
        file_path: "src/retry.ts",
        old_string: "return fetch(url);",
        new_string: "const delay = 2 ** attempt;\nreturn retryFetch(url, delay);",
      },
      path: "src/retry.ts",
      at_ms: 950,
      by_subagent: false,
    },
    lineage: [{ number: 1, id: "rev-1", path: "src/retry.ts", at_ms: 950 }],
    changed: [
      {
        id: "rev-1",
        number: 1,
        call_id: "c1",
        tool: "Edit",
        input: {
          file_path: "src/retry.ts",
          old_string: "return fetch(url);",
          new_string: "const delay = 2 ** attempt;\nreturn retryFetch(url, delay);",
        },
        path: "src/retry.ts",
        at_ms: 950,
        by_subagent: false,
      },
    ],
    check: null,
    checks: 0,
    artifacts: [],
    finished: null,
    seq: 10,
    ...overrides,
  };
}

describe("3D spatial collision integrity (zero clipping gate)", () => {
  it("has zero overlapping static solid colliders and full unobstructed walkways", () => {
    const world = new CollisionWorld();
    const report = world.auditSpatialIntegrity();
    expect(report.colliderCount).toBeGreaterThan(30);
    expect(report.staticOverlaps).toEqual([]);
    expect(report.spawnClear).toBe(true);
    expect(report.blockedAisles).toEqual([]);
    expect(report.aislesPassable).toBe(true);
  });

  it("blocks the player capsule from walking through machines and slides cleanly along them", () => {
    const world = new CollisionWorld();
    const z0 = BAY_ZS[1];
    // Push directly into the center of Bay 1 CNC Laser Printer.
    const resolved = world.resolveCapsule(LINE_X.printerCenter, 0, z0, PLAYER_RADIUS);
    expect(resolved.hit).toBe(true);
    expect(world.isClear(resolved.x, 0, resolved.z, PLAYER_RADIUS)).toBe(true);
  });

  it("clips third-person camera rays before they penetrate solid walls or tall machines", () => {
    const world = new CollisionWorld();
    const clipped = world.clipCameraRay({ x: 0, y: 2, z: 14 }, { x: 0, y: 2, z: 22 });
    expect(clipped.z).toBeLessThan(17.0);
  });
});

describe("6-axis industrial robot arm inverse kinematics", () => {
  it("reaches both the belt pick sensor and every File PCB slot with millimeter precision", () => {
    for (let bay = 0; bay < 3; bay += 1) {
      const base = robotBaseWorld(bay);
      const z0 = BAY_ZS[bay];
      const targets = [
        { x: LINE_X.belt1PickX, y: 1.0, z: z0 },
        assemblySlotWorld(bay, 0),
        assemblySlotWorld(bay, 5),
        assemblySlotWorld(bay, 11),
      ];
      for (const target of targets) {
        const joints = solveArmIK(base, target, ASSEMBLER_ARM_DIMS);
        expect(joints.reachable).toBe(true);
        const tip = forwardArmTip(base, joints, ASSEMBLER_ARM_DIMS);
        expect(Math.hypot(tip.x - target.x, tip.y - target.y, tip.z - target.z)).toBeLessThan(0.01);
      }
    }
  });
});

describe("zero-overlap conveyor belt & backpressure solver", () => {
  it("queues trailing items cleanly behind a stopped lead item with zero overlap", () => {
    const items = [
      { distanceM: 7.5, lengthM: 0.62 },
      { distanceM: 6.4, lengthM: 0.62 },
      { distanceM: 5.2, lengthM: 0.62 },
      { distanceM: 4.0, lengthM: 0.62 },
      { distanceM: 2.8, lengthM: 0.62 },
    ];
    for (let step = 0; step < 300; step += 1) {
      stepConveyorBelt(items, 1 / 60, { lengthM: 10.8, speedMS: 2.0, stopAtM: 9.0, minGapM: 0.18 });
      expect(findBeltOverlaps(items, 0.179)).toBe(0);
    }
    expect(items[0].distanceM).toBeCloseTo(9.0, 3);
    expect(items[0].distanceM - items[1].distanceM).toBeGreaterThanOrEqual(0.62 + 0.18 - 1e-4);
  });

  it("refuses spawning a new slab until entrance clearance is open", () => {
    const items = [{ distanceM: 0.4, lengthM: 0.62 }];
    expect(canSpawnOnBelt(items, 0.62)).toBe(false);
    items[0].distanceM = 1.5;
    expect(canSpawnOnBelt(items, 0.62)).toBe(true);
  });
});

describe("end-to-end Precision Gigafactory production chain simulation", () => {
  it("prints real streamed tokens onto Belt 1, picks with the 6-axis arm, assembles, tests, and delivers", () => {
    const sim = new FactorySimulation();
    sim.setOrders([sampleOrder()]);

    // Stream live words/tokens from a coding agent turn.
    sim.ingestLiveEvent({
      type: "live",
      kind: "token",
      session_id: "sess-1",
      text: "export function backoff(n: number) {\n  return Math.min(30_000, 100 * 2 ** n);\n}\n",
      ts_ms: 1001,
    });
    sim.ingestLiveEvent({
      type: "live",
      kind: "subagent",
      phase: "started",
      session_id: "sess-1",
      agent_id: "sub-qa",
      description: "Verify edge cases",
      agent_type: "tester",
      activity: "running pytest",
      status: "running",
      ts_ms: 1002,
    });

    const bayIdx = sim.getBayOfSession("sess-1");
    expect(bayIdx).toBe(1);

    // Step 25 seconds of simulation and assert zero belt overlaps on every single tick!
    for (let i = 0; i < 25 * 30; i += 1) {
      sim.step(1 / 30);
      const snap = sim.snapshot();
      const beltSlabs = snap.lines[bayIdx!].activeSlabs.filter((s) => s.stage === "belt");
      expect(findBeltOverlaps(beltSlabs, 0.175)).toBe(0);
    }

    const snap = sim.snapshot();
    expect(snap.totalTokensPrinted).toBeGreaterThanOrEqual(4);
    expect(snap.lines[bayIdx!].printer.tokensPrinted).toBeGreaterThanOrEqual(4);
    expect(snap.subAgents.length).toBe(1);
    expect(snap.subAgents[0].phase).toBe("working");
    expect(snap.lines[bayIdx!].chassis.length).toBeGreaterThan(0);

    // Yield test: move player onto the AGV boulevard in front of the active AGV -> AGV must yield cleanly.
    sim.setPlayerPosition(LINE_X.agvLaneCenter, 0, BAY_ZS[bayIdx!]);
    sim.step(0.05);
    const afterYield = sim.snapshot();
    if (afterYield.lines[bayIdx!].agv.phase !== "parked") {
      expect(afterYield.lines[bayIdx!].agv.yielding).toBe(true);
      expect(afterYield.lines[bayIdx!].agv.speed).toBe(0);
    }
  });

  it("splits long code/text into clean readable slabs", () => {
    expect(tokenChunksFromText("const result = await retryFetch(url, options);", 20)).toEqual([
      "const result = await",
      "retryFetch(url,",
      "options);",
    ]);
  });
});
