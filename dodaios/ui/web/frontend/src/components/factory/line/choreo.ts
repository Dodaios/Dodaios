/**
 * How one order's workpiece moves down its line. Pure: no drawing, no clock.
 *
 * Two things are kept apart here on purpose. What is KNOWN about an order is
 * its evidence: a change was recorded, a check ran, the turn ended. What is
 * SHOWN is a carrier that travels from machine to machine. The carrier may
 * only go as far as the evidence reaches (`targetNode`); how it gets there,
 * and how long a machine takes over it, is staging.
 *
 * One line has one carrier. A late or repeated reading of the same order
 * changes nothing; a new order of the same thread starts the carrier again
 * at the first machine.
 */

/** The places a carrier rests at, in the order of the line. */
export type Node = "cast" | "queue" | "press" | "inspect" | "pick" | "cradle" | "top" | "bench";

export const NODES: readonly Node[] = ["cast", "queue", "press", "inspect", "pick", "cradle", "top", "bench"];

/** What a machine does to the carrier; `null` while it only travels or rests. */
export type Operation = "cast" | "press" | "inspect" | "grip" | "lift" | "dock";

/** What is known about an order, as far as the line cares. */
export interface Evidence {
  /** Thread and turn: a new value is a new order. */
  orderId: string;
  /** The output the piece shows (a revision or a produced file), or null before the first. */
  stampId: string | null;
  /** The latest recorded check; `current` when it ran after the latest output. */
  check: { id: string; passed: boolean; current: boolean } | null;
  /** The turn ended well: only then is the piece delivered to the bench. */
  delivered: boolean;
}

export interface Carrier {
  orderId: string;
  /** Where it rests, or where it left from while it moves. */
  node: Node;
  /** Where it is going; equal to `node` at rest and during a machine's work in place. */
  to: Node;
  operation: Operation | null;
  /** Seconds into the current move or operation, and its length; 0 at rest. */
  t: number;
  duration: number;
  /** The slab was poured for this order. */
  cast: boolean;
  /** The output the plate carries, and the one a running press is about to stamp. */
  stamped: string | null;
  pending: string | null;
  /** The check whose mark the plate carries. */
  inspected: string | null;
  /** Seconds it has waited on the lift for the person. */
  waited: number;
}

/** Seconds a machine works on a piece. Staging, not evidence. */
export const OPERATION_S: Record<Operation, number> = { cast: 22, press: 18, inspect: 20, grip: 15, lift: 13, dock: 8 };

/** Seconds the carrier travels between two neighbouring belt nodes. */
const TRAVEL_S: Partial<Record<Node, number>> = { cast: 7, queue: 4, press: 21, inspect: 7 };

/** The lift leaves without the person after this long. */
export const LIFT_WAIT_S = 22;

const rank = (node: Node) => NODES.indexOf(node);

/** The furthest place the evidence allows the piece to be. */
export function targetNode(evidence: Evidence): Node {
  if (evidence.delivered) return "bench";
  if (evidence.check?.current) return evidence.check.passed ? "pick" : "inspect";
  if (evidence.stampId) return "press";
  return "queue";
}

/** A carrier for an order nobody watched: already where its evidence puts it. */
export function settledCarrier(evidence: Evidence): Carrier {
  const node = targetNode(evidence);
  const atPress = rank(node) >= rank("press");
  const atInspect = rank(node) >= rank("inspect");
  return {
    orderId: evidence.orderId, node, to: node, operation: null, t: 0, duration: 0, cast: true,
    stamped: atPress ? evidence.stampId : null, pending: null,
    inspected: atInspect && evidence.check ? evidence.check.id : null, waited: 0,
  };
}

/** A carrier at the start of the line: a new order, or a recorded run shown again. */
export function freshCarrier(evidence: Evidence): Carrier {
  return {
    orderId: evidence.orderId, node: "cast", to: "cast", operation: null, t: 0, duration: 0, cast: false,
    stamped: null, pending: null, inspected: null, waited: 0,
  };
}

function begin(carrier: Carrier, to: Node, operation: Operation | null, duration: number): void {
  carrier.to = to;
  carrier.operation = operation;
  carrier.duration = duration;
  carrier.t = 0;
}

function arrive(carrier: Carrier): void {
  if (carrier.operation === "cast") carrier.cast = true;
  if (carrier.operation === "press") carrier.stamped = carrier.pending;
  if (carrier.operation === "inspect") carrier.inspected = carrier.pending;
  carrier.node = carrier.to;
  carrier.operation = null;
  carrier.pending = null;
  carrier.t = 0;
  carrier.duration = 0;
  carrier.waited = 0;
}

/** What the world allows right now, apart from the evidence. */
export interface Gates {
  /** The person stands on the lift, or nobody is near enough to wait for. */
  liftReady: boolean;
  /** The lift is at the lower landing. */
  liftHome: boolean;
}

/** What a resting carrier does next, if anything. */
function decide(carrier: Carrier, evidence: Evidence, gates: Gates, dt: number): void {
  const { node } = carrier;
  if (node === "cast" && !carrier.cast) {
    begin(carrier, "cast", "cast", OPERATION_S.cast);
    return;
  }
  if (node === "press" && evidence.stampId && carrier.stamped !== evidence.stampId) {
    carrier.pending = evidence.stampId;
    begin(carrier, "press", "press", OPERATION_S.press);
    return;
  }
  if (node === "inspect" && evidence.check?.current && carrier.inspected !== evidence.check.id) {
    carrier.pending = evidence.check.id;
    begin(carrier, "inspect", "inspect", OPERATION_S.inspect);
    return;
  }
  const target = targetNode(evidence);
  const here = rank(node);
  const goal = rank(target);
  if (goal > here) {
    const next = NODES[here + 1];
    if (node === "pick") {
      // The gripper needs the lift at the lower landing to set the sled down on.
      if (gates.liftHome) begin(carrier, next, "grip", OPERATION_S.grip);
    } else if (node === "cradle") {
      // The lift waits for a person who is on the way, but not for ever.
      carrier.waited += dt;
      if (gates.liftReady || carrier.waited >= LIFT_WAIT_S) begin(carrier, next, "lift", OPERATION_S.lift);
    } else if (node === "top") begin(carrier, next, "dock", OPERATION_S.dock);
    else begin(carrier, next, null, TRAVEL_S[node] ?? 6);
    return;
  }
  // New work after a check: the piece goes back to the press for the next output.
  if (goal < here && (node === "inspect" || node === "pick")) {
    const back = NODES[here - 1];
    begin(carrier, back, null, TRAVEL_S[back] ?? 6);
  }
}

/**
 * Move a line's carrier on by `dt` seconds. A different `orderId` replaces
 * the carrier by a fresh one at the first machine.
 */
export function advance(carrier: Carrier | null, evidence: Evidence, dt: number, gates: Gates): Carrier {
  let next = carrier;
  if (!next || next.orderId !== evidence.orderId) next = freshCarrier(evidence);
  if (next.duration > 0) {
    next.t += dt;
    if (next.t >= next.duration) arrive(next);
    return next;
  }
  decide(next, evidence, gates, dt);
  return next;
}

/** How far the current move or operation is, 0 to 1; 0 at rest. */
export function progress(carrier: Carrier): number {
  return carrier.duration > 0 ? Math.min(1, carrier.t / carrier.duration) : 0;
}

/** The output the plate shows right now: a press reveals its stamp when the platen lifts. */
export function shownStamp(carrier: Carrier): string | null {
  if (carrier.operation === "press" && progress(carrier) >= PRESS_REVEAL) return carrier.pending;
  return carrier.stamped;
}

/** The check mark the plate shows right now: the hammer falls late in the inspection. */
export function shownCheck(carrier: Carrier): string | null {
  if (carrier.operation === "inspect" && progress(carrier) >= INSPECT_REVEAL) return carrier.pending;
  return carrier.inspected;
}

export const PRESS_REVEAL = 0.5;
export const INSPECT_REVEAL = 0.72;

/** The machine a carrier is at or heading for: where its operator stands. */
export function stationOf(carrier: Carrier): Node {
  return carrier.duration > 0 ? carrier.to : carrier.node;
}
