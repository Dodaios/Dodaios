import { describe, expect, it } from "vitest";

import { consoleFace, faceKey } from "../line/faces";
import { beltHeight, INCLINE_X0, INCLINE_X1, LEVEL_1, NODE_X, sledOnBelt, walkHeight } from "../line/geometry";
import { plateLines } from "../line/plateArt";
import type { FactoryOrder } from "../data/orders";
import { lineFrame, MAX_LINES, planShaft, STOP_DROP, stopFrame, stopLevel, trackLevel, trackPoint, TRACK_RADIUS } from "./layout";
import { STEP_M, toWorld, Walk, type Frame } from "./walk";

const ORIGIN: Frame = { x: 0, y: 0, z: 0, yaw: 0 };

describe("the shaft's plan", () => {
  it("holds between one and the most lines", () => {
    expect(planShaft(0).lines).toBe(1);
    expect(planShaft(99).lines).toBe(MAX_LINES);
  });

  it("is level at every stop, at that stop's height", () => {
    const plan = planShaft(4);
    plan.stopAngles.forEach((angle, index) => {
      expect(trackLevel(plan, angle)).toBeCloseTo(stopLevel(index));
      expect(trackLevel(plan, angle - 0.1)).toBeCloseTo(stopLevel(index));
      expect(trackLevel(plan, angle + 0.1)).toBeCloseTo(stopLevel(index));
      expect(trackPoint(plan, angle).pitch).toBeCloseTo(0);
    });
  });

  it("only ever runs downhill from the portal to the last stop", () => {
    const plan = planShaft(3);
    let before = trackLevel(plan, plan.startAngle);
    expect(before).toBeGreaterThan(0);
    for (let angle = plan.startAngle; angle <= plan.endAngle; angle += 0.02) {
      const level = trackLevel(plan, angle);
      expect(level).toBeLessThanOrEqual(before + 1e-9);
      before = level;
    }
    expect(before).toBeCloseTo(-2 * STOP_DROP);
  });

  it("puts each plaza inside the track and points its line away from the wall", () => {
    const plan = planShaft(3);
    plan.stopAngles.forEach((_, index) => {
      const stop = stopFrame(plan, index);
      expect(Math.hypot(stop.x, stop.z)).toBeLessThan(TRACK_RADIUS);
      const inward = toWorld(stop, 10, 0, 0);
      expect(Math.hypot(inward.x, inward.z)).toBeLessThan(Math.hypot(stop.x, stop.z));
      const far = toWorld(lineFrame(plan, index), 70, 0, 0);
      expect(Math.hypot(far.x, far.z)).toBeLessThan(TRACK_RADIUS);
    });
  });

  it("slants neighbouring lines to opposite sides, so they cross", () => {
    const plan = planShaft(2);
    expect(Math.sign(lineFrame(plan, 0).yaw - stopFrame(plan, 0).yaw)).toBe(-Math.sign(lineFrame(plan, 1).yaw - stopFrame(plan, 1).yaw));
  });
});

describe("where a person can stand", () => {
  it("finds footing on a deck and none beside it", () => {
    const walk = new Walk();
    walk.deck(ORIGIN, 0, 10, 0, 3, 5, "deck");
    expect(walk.footing(5, 5, 1)?.y).toBe(5);
    expect(walk.footing(11, 5, 1)).toBeNull();
    expect(walk.footing(5, 5 + STEP_M + 0.2, 1)).toBeNull();
  });

  it("climbs a stair and joins the deck at its head", () => {
    const walk = new Walk();
    walk.deck(ORIGIN, 0, 10, 0, 3, 0, "low");
    walk.ramp(ORIGIN, 10, 20, 0, 3, 0, 6, "stair");
    walk.deck(ORIGIN, 20, 30, 0, 3, 6, "high");
    let x = 5;
    let y = 0;
    for (let step = 0; step < 100; step += 1) {
      const moved = walk.step(x, y, 1, x + 0.2, 1, null);
      expect(moved).not.toBeNull();
      if (!moved) return;
      x = moved.x;
      y = moved.footing.y;
    }
    expect(x).toBeCloseTo(25);
    expect(y).toBe(6);
  });

  it("slides along an edge instead of stepping off it", () => {
    const walk = new Walk();
    const patch = walk.deck(ORIGIN, 0, 10, 0, 3, 0, "deck");
    const moved = walk.step(5, 0, 2.9, 5.3, 3.4, patch);
    expect(moved?.x).toBeCloseTo(5.3);
    expect(moved?.z).toBeCloseTo(2.9);
    expect(walk.step(9.9, 0, 2.9, 10.4, 3.4, patch)).toBeNull();
  });

  it("works in a turned frame", () => {
    const walk = new Walk();
    const frame: Frame = { x: 100, y: 20, z: -50, yaw: 1.1 };
    walk.deck(frame, 0, 10, -1, 1, 0, "turned");
    const inside = toWorld(frame, 5, 0, 0);
    const outside = toWorld(frame, 5, 0, 3);
    expect(walk.footing(inside.x, 20, inside.z)?.y).toBe(20);
    expect(walk.footing(outside.x, 20, outside.z)).toBeNull();
  });

  it("carries a person on a lift and keeps them off it while it is away", () => {
    const walk = new Walk();
    let travel = 0;
    walk.deck(ORIGIN, 0, 5, 0, 3, 0, "landing");
    walk.add({ frame: ORIGIN, x0: 4.9, x1: 10, z0: 0, z1: 3, y0: 0, y1: 0, lift: () => travel, tag: "lift" });
    expect(walk.step(4, 0, 1, 6, 1, null)?.footing.patch.tag).toBe("lift");
    travel = 0.3;
    expect(walk.footing(6, 0, 1)?.y).toBeCloseTo(0.3);
    travel = 7;
    expect(walk.step(4, 0, 1, 6, 1, null)).toBeNull();
    expect(walk.footing(6, 7, 1)?.y).toBe(7);
  });

  it("has a round plaza", () => {
    const walk = new Walk();
    walk.add({ frame: ORIGIN, x0: 0, x1: 0, z0: 0, z1: 0, y0: 0, y1: 0, radius: 4, tag: "plaza" });
    expect(walk.footing(2.5, 0, 2.5)).not.toBeNull();
    expect(walk.footing(3.5, 0, 3.5)).toBeNull();
  });

  it("bridges small platform seams instead of snagging on a centimetre gap", () => {
    const walk = new Walk();
    const first = walk.deck(ORIGIN, 0, 10, 0, 3, 6, "first");
    walk.deck(ORIGIN, 10.2, 20, 0, 3, 6, "second");
    const moved = walk.step(9.9, 6, 1.5, 10.05, 1.5, first);
    expect(moved).not.toBeNull();
    expect(moved?.x).toBeCloseTo(10.05);
    expect(moved?.footing.y).toBeCloseTo(6);
    expect(moved?.footing.patch.tag).toBe("second");
  });

  it("finds ground below when descending from a jump", () => {
    const walk = new Walk();
    walk.deck(ORIGIN, 0, 10, 0, 3, 6, "deck");
    expect(walk.groundBelow(5, 7.2, 1.5, 3)?.y).toBe(6);
    expect(walk.groundBelow(5, 5, 1.5, 3)).toBeNull();
  });
});

describe("the belt line", () => {
  it("rises over the incline and nowhere else", () => {
    expect(beltHeight(INCLINE_X0 - 5)).toBe(beltHeight(0));
    expect(beltHeight(INCLINE_X1 + 5) - beltHeight(0)).toBe(LEVEL_1);
    expect(beltHeight((INCLINE_X0 + INCLINE_X1) / 2) - beltHeight(0)).toBeCloseTo(LEVEL_1 / 2);
    expect(walkHeight(NODE_X.inspect)).toBe(LEVEL_1);
  });

  it("tips a sled onto the incline without a jump", () => {
    const pose = { x: 0, y: 0, z: 0, pitch: 0 };
    let before = sledOnBelt(INCLINE_X0 - 2, pose).y;
    for (let x = INCLINE_X0 - 2; x <= INCLINE_X1 + 2; x += 0.05) {
      const next = sledOnBelt(x, pose);
      expect(Math.abs(next.y - before)).toBeLessThan(0.03);
      before = next.y;
    }
    expect(sledOnBelt(NODE_X.press, pose).pitch).toBe(0);
    expect(sledOnBelt((INCLINE_X0 + INCLINE_X1) / 2, pose).pitch).toBeGreaterThan(0.2);
  });
});

describe("what a console says", () => {
  const say = (key: string, vars?: Record<string, string | number>) => `${key}${vars ? JSON.stringify(vars) : ""}`;
  const order: FactoryOrder = {
    session_id: "s", code: "abc123", title: "Fix it", provider: "p", agent: "claude", agent_label: "Agent", model: "", folder: "f", started_by: "",
    running: true, updated_ms: 1, order: { turn_id: "t", number: 3, text: "Fix it please", started_ms: 1000 }, state: "working", waiting_on: [],
    question: null, revisions: 0, files: 0, revision: null, lineage: [], changed: [], check: null, checks: 0, artifacts: [], finished: null, seq: 1,
  };
  const carrier = { orderId: "s:t", node: "press" as const, to: "press" as const, operation: null, t: 0, duration: 0, cast: true, stamped: null, pending: null, inspected: null, waited: 0 };

  it("says plainly that a line has no order", () => {
    const face = consoleFace("press", null, null, 0, 0, say);
    expect(face.headline).toBe("console.no_order");
    expect(face.tone).toBe("idle");
    expect(face.hue).toBeNull();
  });

  it("never claims a check that was not recorded", () => {
    const face = consoleFace("inspection", order, carrier, 0.3, 2000, say);
    expect(face.headline).toBe("console.inspection.none");
    expect(face.tone).toBe("idle");
  });

  it("marks a check that predates the latest change as stale, not as passed", () => {
    const stale = { ...order, revisions: 3, check: { id: "c", command: "pytest", kind: "test" as const, passed: true, summary: "ok", at_ms: 1500, revision: 2 } };
    expect(consoleFace("inspection", stale, carrier, 0.3, 2000, say).headline).toBe("console.inspection.stale");
  });

  it("tells a live fact from a recorded one by its age", () => {
    const live = consoleFace("caster", order, carrier, 0.3, 5000, say);
    const recorded = consoleFace("caster", order, carrier, 0.3, 500_000, say);
    expect(live.lines[0]).toContain("console.live");
    expect(recorded.lines[0]).toContain("console.recorded");
    expect(faceKey(live)).not.toBe(faceKey(recorded));
  });

  it("puts a waiting question on every console of the line", () => {
    const asking = { ...order, state: "question" as const };
    for (const station of ["caster", "press", "inspection", "gripper", "bench"] as const) {
      const face = consoleFace(station, asking, carrier, 0.3, 2000, say);
      expect(face.tone).toBe("ask");
      expect(face.lines[0]).toBe("console.question");
    }
  });

  it("holds the gripper until the turn has ended", () => {
    expect(consoleFace("gripper", order, carrier, 0.3, 2000, say).headline).toBe("console.gripper.holding");
    const done = { ...order, state: "delivered" as const, finished: { status: "done" as const, at_ms: 1900, error: "" } };
    expect(consoleFace("gripper", done, carrier, 0.3, 2000, say).headline).toBe("console.gripper.released");
  });
});

describe("the lines a plate has room for", () => {
  const lines = [
    ...Array.from({ length: 6 }, (_, index) => ({ kind: "ctx" as const, text: `context ${index}` })),
    { kind: "del" as const, text: "old" }, { kind: "add" as const, text: "new one" }, { kind: "add" as const, text: "new two" },
    ...Array.from({ length: 12 }, (_, index) => ({ kind: "add" as const, text: `more ${index}` })),
  ];

  it("shows everything that fits", () => {
    expect(plateLines(lines.slice(0, 5), 9)).toEqual({ shown: lines.slice(0, 5), more: 0 });
  });

  it("starts at the first change and counts what it had to leave out", () => {
    const { shown, more } = plateLines(lines, 6);
    expect(shown).toHaveLength(6);
    expect(shown[0].text).toBe("context 5");
    expect(shown[1].kind).toBe("del");
    expect(more).toBe(15 - 5);
  });
});
