import { describe, expect, it } from "vitest";

import {
  INSPECT_REVEAL, LIFT_WAIT_S, OPERATION_S, PRESS_REVEAL, advance, freshCarrier, progress, settledCarrier, shownCheck, shownStamp, stationOf,
  targetNode, type Carrier, type Evidence, type Gates, type Node,
} from "./choreo";

const OPEN: Gates = { liftReady: true, liftHome: true };

function evidence(over: Partial<Evidence> = {}): Evidence {
  return { orderId: "s:t1", stampId: null, check: null, delivered: false, ...over };
}

/** Run a carrier until it rests, or for at most `seconds`. Returns the nodes it rested at. */
function run(carrier: Carrier | null, facts: Evidence, seconds: number, gates: Gates = OPEN): { carrier: Carrier; rests: Node[] } {
  let current = carrier;
  const rests: Node[] = [];
  let resting = false;
  for (let elapsed = 0; elapsed < seconds; elapsed += 0.25) {
    current = advance(current, facts, 0.25, gates);
    const idle = current.duration === 0;
    if (idle && !resting && rests[rests.length - 1] !== current.node) rests.push(current.node);
    resting = idle;
  }
  return { carrier: current as Carrier, rests };
}

describe("how far the evidence lets a piece go", () => {
  it("waits before the press until a first output is recorded", () => {
    expect(targetNode(evidence())).toBe("queue");
  });

  it("stays at the press while outputs come without a check", () => {
    expect(targetNode(evidence({ stampId: "r1" }))).toBe("press");
  });

  it("goes to the pick-up after a passed check and holds in the inspection after a failed one", () => {
    expect(targetNode(evidence({ stampId: "r1", check: { id: "c1", passed: true, current: true } }))).toBe("pick");
    expect(targetNode(evidence({ stampId: "r1", check: { id: "c1", passed: false, current: true } }))).toBe("inspect");
  });

  it("takes a check that is older than the latest output for no check at all", () => {
    expect(targetNode(evidence({ stampId: "r2", check: { id: "c1", passed: true, current: false } }))).toBe("press");
  });

  it("reaches the bench only when the turn ended well", () => {
    expect(targetNode(evidence({ stampId: "r1", check: { id: "c1", passed: true, current: true } }))).not.toBe("bench");
    expect(targetNode(evidence({ delivered: true }))).toBe("bench");
  });
});

describe("one carrier per order", () => {
  it("pours once, then waits at the press for an output that is not there yet", () => {
    const { carrier, rests } = run(null, evidence(), 80);
    expect(rests).toEqual(["cast", "queue"]);
    expect(carrier.cast).toBe(true);
    expect(carrier.stamped).toBeNull();
  });

  it("crosses every machine of a delivered order, in order, and stops at the bench", () => {
    const facts = evidence({ stampId: "r2", check: { id: "c1", passed: true, current: true }, delivered: true });
    const { carrier, rests } = run(null, facts, 400);
    expect(rests).toEqual(["cast", "queue", "press", "inspect", "pick", "cradle", "top", "bench"]);
    expect(carrier.stamped).toBe("r2");
    expect(carrier.inspected).toBe("c1");
  });

  it("is the same carrier however often the same reading arrives", () => {
    const facts = evidence({ stampId: "r1" });
    const first = run(null, facts, 120).carrier;
    const snapshot = { ...first };
    const again = run(first, { ...facts }, 60).carrier;
    expect(again).toBe(first);
    expect(again).toEqual(snapshot);
  });

  it("stamps again when a new output arrives while the piece stands in the press", () => {
    const first = run(null, evidence({ stampId: "r1" }), 120).carrier;
    expect(first.node).toBe("press");
    const next = advance(first, evidence({ stampId: "r2" }), 0.25, OPEN);
    expect(next.operation).toBe("press");
    expect(run(next, evidence({ stampId: "r2" }), 40).carrier.stamped).toBe("r2");
  });

  it("sends the piece back to the press when work goes on after a check", () => {
    const failed = evidence({ stampId: "r1", check: { id: "c1", passed: false, current: true } });
    const held = run(null, failed, 200).carrier;
    expect(held.node).toBe("inspect");
    expect(held.inspected).toBe("c1");
    // A second change makes the failed check stale: back to the press, new stamp.
    const retried = evidence({ stampId: "r2", check: { id: "c1", passed: false, current: false } });
    const back = run(held, retried, 120);
    expect(back.carrier.node).toBe("press");
    expect(back.carrier.stamped).toBe("r2");
    // The retry passes: forward again, with the new check's mark.
    const passed = evidence({ stampId: "r2", check: { id: "c2", passed: true, current: true }, delivered: true });
    const done = run(back.carrier, passed, 300).carrier;
    expect(done.node).toBe("bench");
    expect(done.inspected).toBe("c2");
  });

  it("starts over at the first machine for a new order of the same thread", () => {
    const delivered = run(null, evidence({ stampId: "r1", delivered: true }), 400).carrier;
    expect(delivered.node).toBe("bench");
    const next = advance(delivered, evidence({ orderId: "s:t2" }), 0.25, OPEN);
    expect(next).not.toBe(delivered);
    expect(next.node).toBe("cast");
    expect(next.cast).toBe(false);
  });

  it("passes the inspection untouched when no check was recorded", () => {
    const { carrier } = run(null, evidence({ stampId: "r1", delivered: true }), 400);
    expect(carrier.node).toBe("bench");
    expect(carrier.inspected).toBeNull();
  });
});

describe("the lift and the gripper wait for each other", () => {
  const delivered = evidence({ stampId: "r1", delivered: true });

  it("does not grip while the lift is away", () => {
    const { carrier } = run(null, delivered, 300, { liftReady: true, liftHome: false });
    expect(carrier.node).toBe("pick");
    expect(carrier.operation).toBeNull();
  });

  it("holds the lift for a person who is on the way, but not for ever", () => {
    const waiting = run(null, delivered, 100, { liftReady: false, liftHome: true }).carrier;
    expect(waiting.node).toBe("cradle");
    const left = run(waiting, delivered, LIFT_WAIT_S + OPERATION_S.lift + 2, { liftReady: false, liftHome: true }).carrier;
    expect(["top", "bench"]).toContain(left.node);
  });
});

describe("what a settled carrier knows", () => {
  it("stands where the evidence has it, with the marks it would have got on the way", () => {
    const carrier = settledCarrier(evidence({ stampId: "r3", check: { id: "c2", passed: true, current: true } }));
    expect(carrier.node).toBe("pick");
    expect(carrier.stamped).toBe("r3");
    expect(carrier.inspected).toBe("c2");
    expect(carrier.cast).toBe(true);
  });

  it("carries no stamp before the press", () => {
    expect(settledCarrier(evidence()).stamped).toBeNull();
  });
});

describe("what is shown during a machine's work", () => {
  it("shows the new stamp only once the platen lifts", () => {
    const carrier = freshCarrier(evidence());
    Object.assign(carrier, { node: "press", to: "press", operation: "press", duration: OPERATION_S.press, pending: "r1", cast: true });
    carrier.t = OPERATION_S.press * (PRESS_REVEAL - 0.05);
    expect(shownStamp(carrier)).toBeNull();
    carrier.t = OPERATION_S.press * (PRESS_REVEAL + 0.05);
    expect(shownStamp(carrier)).toBe("r1");
    expect(progress(carrier)).toBeCloseTo(PRESS_REVEAL + 0.05);
  });

  it("shows a check's mark only once the marking ram has struck", () => {
    const carrier = freshCarrier(evidence());
    Object.assign(carrier, { node: "inspect", to: "inspect", operation: "inspect", duration: OPERATION_S.inspect, pending: "c1", cast: true });
    carrier.t = OPERATION_S.inspect * (INSPECT_REVEAL - 0.05);
    expect(shownCheck(carrier)).toBeNull();
    carrier.t = OPERATION_S.inspect * (INSPECT_REVEAL + 0.05);
    expect(shownCheck(carrier)).toBe("c1");
  });

  it("puts the operator at the machine the piece is heading for", () => {
    const carrier = freshCarrier(evidence());
    Object.assign(carrier, { node: "queue", to: "press", duration: 4, t: 1, cast: true });
    expect(stationOf(carrier)).toBe("press");
    Object.assign(carrier, { duration: 0, t: 0 });
    expect(stationOf(carrier)).toBe("queue");
  });
});
