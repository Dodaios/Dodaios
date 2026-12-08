import { BoxGeometry, Matrix4, Vector3 } from "three";
import { describe, expect, it } from "vitest";

import { SPECIALIST_WORKSHOP_IDS } from "../data/workshopRouter";
import type { FactoryOrder } from "../data/orders";
import { boxBlocks, CollisionGrid, walkableReach } from "./collision";
import { GlbKit } from "./glbKit";
import { OrderFlowSystem } from "./orderFlow";
import {
  BRIDGE_DEPTH_M, buildViaductCurve, HEADROOM_M, LEVEL_CROSSING_HALF_W, LEVEL_CROSSING_INNER_R, LEVEL_CROSSING_OUTER_R,
  RING_INNER_R, SLED_HEIGHT_M, TRUNK_ANGLES_DEG, VIADUCT_DEPTH_M, walkBridgeLines, walkwayAbove, WORKSHOP_SITES,
} from "./topology";
import { Walk, type Frame } from "./walk";

const ORIGIN: Frame = { x: 0, y: 0, z: 0, yaw: 0 };

function floorWithWall(): { walk: Walk; grid: CollisionGrid } {
  const walk = new Walk();
  walk.deck(ORIGIN, -5, 5, -5, 5, 0, "floor");
  const grid = CollisionGrid.forPatches(walk.all());
  // A wall 0.4 m thick across the floor at x = 0, from z = -5 to z = 2, 2.5 m high.
  grid.addGeometry(new BoxGeometry(0.4, 2.5, 7), new Matrix4().makeTranslation(0, 1.25, -1.5));
  return { walk, grid };
}

describe("what a person bumps into", () => {
  it("is stopped by a wall and fits beside it", () => {
    const { grid } = floorWithWall();
    expect(grid.fits(0, 0, -2)).toBe(false);
    expect(grid.fits(-2, 0, -2)).toBe(true);
    expect(grid.fits(0, 0, 4)).toBe(true);
  });

  it("is not stopped by the floor under them or a beam above their head", () => {
    const walk = new Walk();
    walk.deck(ORIGIN, -5, 5, -5, 5, 0, "floor");
    const grid = CollisionGrid.forPatches(walk.all());
    grid.addGeometry(new BoxGeometry(10, 0.2, 10), new Matrix4().makeTranslation(0, -0.1, 0));
    grid.addGeometry(new BoxGeometry(10, 0.3, 0.3), new Matrix4().makeTranslation(0, 2.4, 0));
    expect(grid.fits(0, 0, 0)).toBe(true);
    expect(grid.fits(0, 1.0, 0)).toBe(false);
  });

  it("walks round a wall to the far side, never through it", () => {
    const { walk, grid } = floorWithWall();
    const [around] = walkableReach(walk, grid, { x: -3, y: 0, z: -3 }, [{ x: 3, y: 0, z: -3 }]);
    expect(around).toBe(true);
    const blocked = floorWithWall();
    blocked.grid.addGeometry(new BoxGeometry(0.4, 2.5, 3), new Matrix4().makeTranslation(0, 1.25, 3.5));
    const [through] = walkableReach(blocked.walk, blocked.grid, { x: -3, y: 0, z: -3 }, [{ x: 3, y: 0, z: -3 }]);
    expect(through).toBe(false);
  });

  it("keeps the camera on the near side of a wall", () => {
    const { grid } = floorWithWall();
    const distance = grid.clearDistance(new Vector3(-3, 1.5, -2), new Vector3(1, 0, 0), 8);
    expect(distance).toBeLessThan(3);
    expect(distance).toBeGreaterThan(2);
  });

  it("cannot step into a sled's box", () => {
    const sled = { x: 0, y: 0, z: 0, dirX: 1, dirZ: 0, halfL: 2, halfW: 1.3, height: 4 };
    expect(boxBlocks(sled, 1.5, 0, 0.5, 0.32)).toBe(true);
    expect(boxBlocks(sled, 0, 0, 2, 0.32)).toBe(false);
    expect(boxBlocks(sled, 0, 5, 0, 0.32)).toBe(false);
  });
});

describe("where a stair meets a floor", () => {
  it("takes the stair from its first tread instead of walking under it", () => {
    const walk = new Walk();
    walk.deck(ORIGIN, -5, 5, -2, 2, 0, "floor");
    walk.ramp(ORIGIN, 0, 4, -1, 1, 0.3, 2.3, "stair");
    expect(walk.footing(0.3, 0, 0)?.patch.tag).toBe("stair");
  });
});

describe("rails and walkways", () => {
  it("never run a rail through a walk bridge: over with headroom or under with room for a loaded sled", () => {
    for (const id of SPECIALIST_WORKSHOP_IDS) {
      const curve = buildViaductCurve(id);
      const length = curve.getLength();
      for (let d = 0; d <= length; d += 0.25) {
        const p = curve.getPointAt(d / length);
        for (const line of walkBridgeLines()) {
          const dx = line.to.x - line.from.x;
          const dz = line.to.z - line.from.z;
          const t = ((p.x - line.from.x) * dx + (p.z - line.from.z) * dz) / (dx * dx + dz * dz);
          if (t < 0 || t > 1) continue;
          const lateral = Math.hypot(p.x - (line.from.x + dx * t), p.z - (line.from.z + dz * t));
          // The bridge's half width and a loaded sled's.
          if (lateral > 1.05 + 1.9) continue;
          const walkY = line.from.y + (line.to.y - line.from.y) * t;
          const clear = p.y - VIADUCT_DEPTH_M >= walkY + HEADROOM_M - 0.05 || p.y + SLED_HEIGHT_M <= walkY - BRIDGE_DEPTH_M + 0.05;
          expect(clear, `${id} at ${d.toFixed(1)} m over a bridge at ${walkY.toFixed(2)} m`).toBe(true);
        }
      }
    }
  });

  it("never climb or fall steeper than a rail can", () => {
    for (const id of SPECIALIST_WORKSHOP_IDS) {
      const curve = buildViaductCurve(id);
      const length = curve.getLength();
      let prev = curve.getPointAt(0);
      for (let d = 1; d <= length; d += 1) {
        const p = curve.getPointAt(d / length);
        const run = Math.hypot(p.x - prev.x, p.z - prev.z);
        // The highest decks sit close to the hub; their rails run down at a funicular grade.
        expect(Math.abs(p.y - prev.y) / Math.max(run, 1e-6), `${id} at ${d} m`).toBeLessThan(0.6);
        prev = p;
      }
    }
  });

  it("cross the ring only at a level crossing, square to the ring", () => {
    for (const id of SPECIALIST_WORKSHOP_IDS) {
      const curve = buildViaductCurve(id);
      const trunk = TRUNK_ANGLES_DEG[WORKSHOP_SITES[id].trunkIndex] * (Math.PI / 180);
      for (let u = 0; u <= 1; u += 0.002) {
        const p = curve.getPointAt(u);
        const r = Math.hypot(p.x, p.z);
        if (r < LEVEL_CROSSING_INNER_R || r > LEVEL_CROSSING_OUTER_R) continue;
        const off = Math.abs(Math.sin(Math.atan2(p.z, p.x) - trunk)) * r;
        expect(off, id).toBeLessThan(LEVEL_CROSSING_HALF_W - 0.9);
      }
    }
  });

  it("knows the walkways a pier must not stand through", () => {
    expect(walkwayAbove(0, RING_INNER_R + 1, 0)).toBe(0);
    const line = walkBridgeLines()[0];
    const mid = new Vector3().lerpVectors(line.from, line.to, 0.5);
    expect(walkwayAbove(mid.x, mid.z, 0)).toBeCloseTo(mid.y, 3);
    expect(walkwayAbove(80, 80, 0)).toBeNull();
  });
});

function order(id: string, title: string): FactoryOrder {
  return {
    session_id: id, code: id.padEnd(6, "0").slice(0, 6), title, provider: "test", agent: "agent", agent_label: "Agent",
    model: "", folder: "project", started_by: "", running: true, updated_ms: 1000,
    order: { turn_id: `${id}-t`, number: 1, text: title, started_ms: 900 }, state: "working", waiting_on: [],
    question: null, revisions: 0, files: 0, revision: null, lineage: [], changed: [], check: null, checks: 0,
    artifacts: [], finished: null, seq: 1,
  };
}

describe("the sleds", () => {
  const titles = [
    "Refactor the parser", "Assemble the build", "Polish the settings page", "Chart the sales data",
    "Mix the podcast audio", "Render the poster image", "Cut the launch video", "Model the 3D stag", "Design a game level",
  ];

  it("keep a sled's length apart on every rail, all the way round", () => {
    const flow = new OrderFlowSystem(new GlbKit());
    flow.setOrders(titles.map((title, n) => order(`s${n}`, title)));
    let smallest = Infinity;
    for (let t = 0; t < 90; t += 0.05) {
      flow.update(t, false);
      smallest = Math.min(smallest, flow.auditMinSledGap());
    }
    expect(smallest).toBeGreaterThan(4.5);
    flow.dispose();
  });

  it("stop short of a person on a level crossing", () => {
    const flow = new OrderFlowSystem(new GlbKit());
    flow.setOrders(titles.map((title, n) => order(`p${n}`, title)));
    const theta = TRUNK_ANGLES_DEG[0] * (Math.PI / 180);
    const person = { x: Math.cos(theta) * 15.5, y: 0.25, z: Math.sin(theta) * 15.5 };
    flow.setPerson(person);
    for (let t = 0; t < 90; t += 0.05) {
      flow.update(t, false);
      for (const box of flow.movingBoxes()) expect(boxBlocks(box, person.x, person.y, person.z, 0.32)).toBe(false);
    }
    flow.dispose();
  });
});
