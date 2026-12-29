import { spreadDelay } from "@/lib/connectBudget";

/**
 * How long until a polled query is due again, `periodMs` on average.
 *
 * The period is spread around itself (`spreadDelay`: half to one and a half
 * times), so windows and panes that started together do not knock together
 * for ever. The spread is taken from the time of the last answer instead of
 * a fresh random number, for one reason: several components watch the same
 * query, each with its
 * own timer. With a number of their own they would drift apart and send one
 * request each; with the same number they stay due at the same moment and
 * React Query folds them into one request.
 *
 * `lastMs` is when the query last answered, with data or with an error (so a
 * failing endpoint is asked again after a period, not at once); 0 = not yet.
 */
export function nextPollIn(lastMs: number, periodMs: number, now: number = Date.now()): number {
  if (lastMs <= 0) return periodMs;
  const phase = (lastMs % POLL_PHASE_MS) / POLL_PHASE_MS;
  return Math.max(POLL_FLOOR_MS, lastMs + spreadDelay(periodMs, () => phase) - now);
}
/** A prime number of milliseconds: answers a few ms apart land on unrelated phases. */
const POLL_PHASE_MS = 9973;
/** An overdue poll (the machine slept) is asked this soon, not in a tight loop; small, so watchers stay in step. */
const POLL_FLOOR_MS = 250;
