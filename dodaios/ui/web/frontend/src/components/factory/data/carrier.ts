/** The places a carrier rests at, in the order of the line. */
export type Node = "cast" | "queue" | "press" | "inspect" | "pick" | "cradle" | "top" | "bench";

/** What a machine does to the carrier; `null` while it only travels or rests. */
export type Operation = "cast" | "press" | "inspect" | "grip" | "lift" | "dock";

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
