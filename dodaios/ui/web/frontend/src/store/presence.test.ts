import { beforeEach, describe, expect, it } from "vitest";

import { GESTURE_COOLDOWN_MS, MIN_GESTURE_GAP_MS } from "@/lib/presence";
import { usePresenceStore } from "@/store/presence";

const T0 = 1_800_000_000_000;

beforeEach(() => {
  usePresenceStore.getState().reset();
});

describe("play", () => {
  it("holds a gesture for its fallback row and time", () => {
    const store = usePresenceStore.getState();
    expect(store.play("celebrate", T0)).toBe(true);
    const transient = usePresenceStore.getState().transient;
    expect(transient?.gesture).toBe("celebrate");
    expect(transient?.row).toBe("success");
    expect(transient!.until).toBeGreaterThan(T0);
  });

  it("refuses a second gesture inside the minimum gap", () => {
    const store = usePresenceStore.getState();
    expect(store.play("nod", T0)).toBe(true);
    expect(store.play("perk", T0 + MIN_GESTURE_GAP_MS - 1)).toBe(false);
    expect(store.play("perk", T0 + MIN_GESTURE_GAP_MS)).toBe(true);
  });

  it("keeps each gesture's own cooldown on top of the gap", () => {
    const store = usePresenceStore.getState();
    expect(store.play("nod", T0)).toBe(true);
    const later = T0 + MIN_GESTURE_GAP_MS + 1000;
    expect(store.play("nod", later)).toBe(false);
    expect(store.play("nod", later + GESTURE_COOLDOWN_MS.nod)).toBe(true);
  });

  it("greets at most once per two hours", () => {
    const store = usePresenceStore.getState();
    expect(store.play("greet", T0)).toBe(true);
    expect(store.play("greet", T0 + 60 * 60_000)).toBe(false);
    expect(store.play("greet", T0 + GESTURE_COOLDOWN_MS.greet)).toBe(true);
  });

  it("never cuts a turn outcome short", () => {
    const store = usePresenceStore.getState();
    store.outcome("success", T0);
    // Still inside the outcome's 1.5 s: a gesture may not start.
    expect(store.play("perk", T0 + 1000)).toBe(false);
    // Once it is over, gestures flow again.
    expect(store.play("perk", T0 + 2000)).toBe(true);
  });
});

describe("outcome", () => {
  it("holds the outcome row without a gesture", () => {
    usePresenceStore.getState().outcome("error", T0);
    const transient = usePresenceStore.getState().transient;
    expect(transient?.row).toBe("error");
    expect(transient?.gesture).toBeNull();
  });
});

describe("the owed nod", () => {
  it("collapses many finished items into one nod on return", () => {
    const store = usePresenceStore.getState();
    store.oweNod();
    store.oweNod();
    store.oweNod();
    expect(usePresenceStore.getState().nodOwed).toBe(true);
    store.settleNod(T0);
    expect(usePresenceStore.getState().nodOwed).toBe(false);
    expect(usePresenceStore.getState().transient?.gesture).toBe("nod");
    // A second settle with nothing owed plays nothing.
    usePresenceStore.getState().reset();
    usePresenceStore.getState().settleNod(T0);
    expect(usePresenceStore.getState().transient).toBeNull();
  });
});
