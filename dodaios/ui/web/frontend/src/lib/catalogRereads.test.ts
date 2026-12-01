import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { catalogRereads } from "./catalogRereads";

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-12-01T10:00:00Z"));
});
afterEach(() => vi.useRealTimers());

describe("catalogRereads", () => {
  it("asks again while a CLI is still listing its models, then stops", () => {
    const load = vi.fn();
    const rereads = catalogRereads(load);
    rereads.loaded(true);
    vi.advanceTimersByTime(5_000);
    expect(load).toHaveBeenCalledTimes(1);
    rereads.loaded(false);
    vi.advanceTimersByTime(60_000);
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("gives up on a CLI that never answers, until a picker is opened", () => {
    const load = vi.fn();
    const rereads = catalogRereads(load);
    load.mockImplementation(() => rereads.loaded(true));
    rereads.loaded(true);
    vi.advanceTimersByTime(600_000);
    expect(load).toHaveBeenCalledTimes(24);
    rereads.refresh();
    expect(load).toHaveBeenCalledTimes(25);
    rereads.stop();
    vi.advanceTimersByTime(60_000);
    expect(load).toHaveBeenCalledTimes(25);
  });

  it("reads an old catalog again when a picker opens, not a fresh one", () => {
    const load = vi.fn();
    const rereads = catalogRereads(load);
    rereads.loaded(false);
    rereads.refresh();
    expect(load).not.toHaveBeenCalled();
    vi.advanceTimersByTime(61_000);
    rereads.refresh();
    expect(load).toHaveBeenCalledTimes(1);
  });
});
