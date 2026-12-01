import { useEffect, useRef, useState } from "react";

import type { FactoryOrder } from "./orders";
import type { OrderSource } from "./source";

/** How often the orders are read while the Factory is open. */
const POLL_MS = 2000;

/**
 * Keep the newest reading of each thread. A reading that is older than the
 * one already held (a late or repeated answer) is dropped, so an order never
 * steps back; a thread missing from a reading is gone.
 */
export function mergeReadings(held: readonly FactoryOrder[], incoming: readonly FactoryOrder[]): FactoryOrder[] {
  const known = new Map(held.map((order) => [order.session_id, order]));
  let changed = held.length !== incoming.length;
  const merged = incoming.map((order) => {
    const before = known.get(order.session_id);
    if (!before) {
      changed = true;
      return order;
    }
    const sameTurn = before.order?.turn_id === order.order?.turn_id;
    if (sameTurn && order.seq < before.seq) return before;
    if (sameTurn && order.seq === before.seq && order.state === before.state && order.running === before.running
      && order.title === before.title && order.artifacts.length === before.artifacts.length
      && order.question?.id === before.question?.id) return before;
    changed = true;
    return order;
  });
  return changed ? merged : (held as FactoryOrder[]);
}

export interface FactoryOrdersState {
  orders: FactoryOrder[];
  /** The first reading has arrived. */
  ready: boolean;
  /** The last reading failed; the orders shown are the last good ones. */
  failed: boolean;
}

/** The orders of the newest coding threads, read again every two seconds while `active`. */
export function useFactoryOrders(source: OrderSource, limit: number, active: boolean): FactoryOrdersState {
  const [state, setState] = useState<FactoryOrdersState>({ orders: [], ready: false, failed: false });
  const held = useRef<FactoryOrder[]>([]);

  useEffect(() => {
    if (!active) return;
    let live = true;
    let timer = 0;
    let controller: AbortController | null = null;
    const read = async () => {
      controller = new AbortController();
      try {
        const incoming = await source.read(limit, controller.signal);
        if (!live) return;
        const merged = mergeReadings(held.current, incoming);
        const fresh = merged !== held.current;
        held.current = merged;
        setState((known) => (fresh || !known.ready || known.failed ? { orders: merged, ready: true, failed: false } : known));
      } catch (error) {
        if (!live || (error instanceof DOMException && error.name === "AbortError")) return;
        // The world keeps showing the last good reading; the heads-up display says the link is down.
        setState((known) => (known.failed ? known : { ...known, failed: true }));
      }
      if (live) timer = window.setTimeout(() => { void read(); }, POLL_MS);
    };
    void read();
    return () => {
      live = false;
      window.clearTimeout(timer);
      controller?.abort();
    };
  }, [source, limit, active]);

  return state;
}
