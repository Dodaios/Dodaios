import { describe, expect, it } from "vitest";
import { nextPollIn } from "./pollSpread";

describe("when a polled query is due again", () => {
  const PERIOD = 10_000;

  it("keeps the period on average but never the same phase: half to one and a half periods", () => {
    const waits = Array.from({ length: 400 }, (_, i) => nextPollIn(1_700_000_000_000 + i * 37, PERIOD, 1_700_000_000_000 + i * 37));
    expect(Math.min(...waits)).toBeGreaterThanOrEqual(PERIOD / 2);
    expect(Math.max(...waits)).toBeLessThan(PERIOD * 1.5);
    // Spread, not one value: answers a few milliseconds apart are due at clearly different times.
    expect(new Set(waits).size).toBeGreaterThan(300);
    const mean = waits.reduce((sum, w) => sum + w, 0) / waits.length;
    expect(Math.abs(mean - PERIOD)).toBeLessThan(PERIOD * 0.1);
  });

  it("gives every watcher of one query the same moment, so their requests fold into one", () => {
    const answered = 1_700_000_123_456;
    const dueFor = (askedAt: number) => askedAt + nextPollIn(answered, PERIOD, askedAt);
    // Three components recompute at different times after the same answer: all are due at the same instant.
    expect(dueFor(answered + 5)).toBe(dueFor(answered + 900));
    expect(dueFor(answered + 900)).toBe(dueFor(answered + 3_000));
    expect(dueFor(answered + 3_000)).toBe(dueFor(answered + 4_700));
  });

  it("waits a whole period before the first answer, and a short beat when it is overdue", () => {
    expect(nextPollIn(0, PERIOD, 123)).toBe(PERIOD);
    const answered = 1_700_000_000_000;
    // Long overdue (a sleeping machine woke up): soon, but not a tight loop.
    expect(nextPollIn(answered, PERIOD, answered + 60_000)).toBe(250);
  });
});
