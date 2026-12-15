import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { pendingPaneSetups, schedulePaneSetup, SETUP_SLICE_MS } from "./paneSetupQueue";

/** One task boundary: the queue drains on `setImmediate`. */
const nextTask = () => new Promise<void>((resolve) => setImmediate(resolve));

describe("schedulePaneSetup", () => {
  let clock = 0;
  beforeEach(async () => {
    clock = 0;
    vi.spyOn(performance, "now").mockImplementation(() => clock);
    // Start every test on a fresh slice.
    await nextTask();
    await nextTask();
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  /** A build that costs `ms` of main thread. */
  const costing = (ms: number, log: string[], name: string) => () => {
    log.push(name);
    clock += ms;
  };

  it("builds at once while the slice has room, like an effect running it directly", () => {
    const log: string[] = [];
    schedulePaneSetup(costing(1, log, "a"));
    schedulePaneSetup(costing(1, log, "b"));
    expect(log).toEqual(["a", "b"]);
    expect(pendingPaneSetups()).toBe(0);
  });

  it("gives the thread back between builds once a slice is spent", async () => {
    // Sixteen panes mounted in one commit used to build in one task.
    const log: string[] = [];
    for (let pane = 0; pane < 16; pane += 1) {
      schedulePaneSetup(costing(SETUP_SLICE_MS + 4, log, `pane${pane}`));
    }
    expect(log).toEqual(["pane0"]);
    expect(pendingPaneSetups()).toBe(15);
    await nextTask();
    expect(log).toEqual(["pane0", "pane1"]);
    for (let task = 0; task < 20 && pendingPaneSetups() > 0; task += 1) await nextTask();
    expect(log).toEqual(Array.from({ length: 16 }, (_, pane) => `pane${pane}`));
  });

  it("never runs a build whose pane went away before its turn", async () => {
    const log: string[] = [];
    schedulePaneSetup(costing(SETUP_SLICE_MS, log, "first"));
    const cancel = schedulePaneSetup(costing(1, log, "gone"));
    schedulePaneSetup(costing(1, log, "kept"));
    cancel();
    await nextTask();
    expect(log).toEqual(["first", "kept"]);
  });

  it("waits for a later task when asked to, even with room in the slice", async () => {
    const log: string[] = [];
    schedulePaneSetup(costing(0, log, "later"), false);
    expect(log).toEqual([]);
    await nextTask();
    expect(log).toEqual(["later"]);
  });

  it("keeps building the panes behind one whose build threw, and reports it", async () => {
    const reported = vi.spyOn(console, "error").mockImplementation(() => {});
    const log: string[] = [];
    const failure = new Error("no terminal");
    schedulePaneSetup(costing(SETUP_SLICE_MS, log, "first"));
    schedulePaneSetup(() => {
      throw failure;
    });
    schedulePaneSetup(costing(1, log, "after"));
    await nextTask();
    await nextTask();
    expect(log).toEqual(["first", "after"]);
    expect(reported).toHaveBeenCalledWith(failure);
  });
});
