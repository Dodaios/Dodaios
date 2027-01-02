import type { FactoryOrder, OrderState } from "./orders";

/**
 * Which thread's order each line works on. Pure.
 *
 * A line keeps its thread while that thread still has an order, so nothing
 * moves between lines without a cause. A free line takes the most pressing
 * unplaced order. Only when every line is taken does a thread that works or
 * asks replace one that has long finished.
 */

const URGENCY: Record<OrderState, number> = { question: 0, failed: 1, working: 2, delivered: 3, stopped: 4, idle: 5 };

/** Orders a line can show, most pressing first, the newest first among equals. */
export function rankOrders(orders: readonly FactoryOrder[]): FactoryOrder[] {
  return orders
    .filter((order) => order.order !== null)
    .sort((a, b) => URGENCY[a.state] - URGENCY[b.state] || b.updated_ms - a.updated_ms);
}

/** How much of the line an order's evidence covers: the more, the better it shows the whole route. */
function reach(order: FactoryOrder): number {
  const shaped = order.revision !== null || order.artifacts.length > 0;
  return (order.state === "delivered" ? 4 : 0) + (shaped ? 2 : 0) + (order.check ? 1 : 0);
}

/** The order for the first stop: the one whose recorded run crosses the most machines. */
export function tourOrder(orders: readonly FactoryOrder[]): FactoryOrder | null {
  const placed = orders.filter((order) => order.order !== null);
  if (placed.length === 0) return null;
  return [...placed].sort((a, b) => reach(b) - reach(a) || b.updated_ms - a.updated_ms)[0];
}

/**
 * The thread of every line, by line index. `pinned` lines (the one the
 * person is at, the one they follow) are never given to another thread.
 */
export function assignLines(previous: readonly (string | null)[], orders: readonly FactoryOrder[], count: number, pinned: ReadonlySet<number> = new Set()): (string | null)[] {
  const ranked = rankOrders(orders);
  const byId = new Map(ranked.map((order) => [order.session_id, order]));
  const lines: (string | null)[] = Array.from({ length: count }, (_, index) => {
    const held = previous[index] ?? null;
    return held && byId.has(held) ? held : null;
  });
  const taken = new Set(lines.filter((line): line is string => line !== null));
  // The very first placement: the first stop gets the order that shows the whole route.
  if (taken.size === 0) {
    const tour = tourOrder(ranked);
    if (tour) {
      lines[0] = tour.session_id;
      taken.add(tour.session_id);
    }
  }
  const waiting = ranked.filter((order) => !taken.has(order.session_id));
  for (let index = 0; index < count && waiting.length > 0; index += 1) {
    if (lines[index] !== null) continue;
    const next = waiting.shift();
    if (next) lines[index] = next.session_id;
  }
  // Every line is taken: live work may take the place of the longest-finished order.
  for (const order of waiting) {
    if (URGENCY[order.state] > URGENCY.working) break;
    let oldest = -1;
    for (let index = 0; index < count; index += 1) {
      const held = lines[index] ? byId.get(lines[index] as string) : undefined;
      if (!held || pinned.has(index) || URGENCY[held.state] <= URGENCY.working) continue;
      if (oldest < 0 || held.updated_ms < (byId.get(lines[oldest] as string)?.updated_ms ?? 0)) oldest = index;
    }
    if (oldest < 0) break;
    lines[oldest] = order.session_id;
  }
  return lines;
}
