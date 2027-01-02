import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  SIDEBAR_FILTERS_STORAGE_KEY,
  activeSidebarFilterCount,
  hasActiveSidebarFilters,
  parseSidebarFilters,
  useSidebarFiltersStore,
} from "./sidebarFilters";

describe("sidebarFilters store", () => {
  beforeEach(() => {
    localStorage.clear();
    useSidebarFiltersStore.setState({ states: [], flags: "none" });
  });

  it("toggles state filters with OR accumulation and persists to localStorage", () => {
    const store = useSidebarFiltersStore.getState();
    store.toggleState("in_progress");
    store.toggleState("waiting_on_you");
    expect(useSidebarFiltersStore.getState().states).toEqual(["in_progress", "waiting_on_you"]);
    expect(activeSidebarFilterCount(useSidebarFiltersStore.getState())).toBe(2);
    expect(JSON.parse(localStorage.getItem(SIDEBAR_FILTERS_STORAGE_KEY) ?? "{}")).toEqual({
      states: ["in_progress", "waiting_on_you"],
      flags: "none",
    });

    store.toggleState("in_progress");
    expect(useSidebarFiltersStore.getState().states).toEqual(["waiting_on_you"]);

    store.removeState("waiting_on_you");
    expect(hasActiveSidebarFilters(useSidebarFiltersStore.getState())).toBe(false);
    expect(localStorage.getItem(SIDEBAR_FILTERS_STORAGE_KEY)).toBeNull();
  });

  it("switches cleanly between any flag, specific flag kinds, and cleared state", () => {
    const store = useSidebarFiltersStore.getState();
    store.toggleAnyFlag();
    expect(useSidebarFiltersStore.getState().flags).toBe("any");
    expect(activeSidebarFilterCount(useSidebarFiltersStore.getState())).toBe(1);

    // Picking a concrete kind narrows from "any" to that kind.
    store.toggleFlagKind("red");
    expect(useSidebarFiltersStore.getState().flags).toEqual(["red"]);
    store.toggleFlagKind("orange");
    expect(useSidebarFiltersStore.getState().flags).toEqual(["red", "orange"]);
    expect(activeSidebarFilterCount(useSidebarFiltersStore.getState())).toBe(2);

    // Toggling back to "any" replaces the specific list; toggling again clears.
    store.toggleAnyFlag();
    expect(useSidebarFiltersStore.getState().flags).toBe("any");
    store.toggleAnyFlag();
    expect(useSidebarFiltersStore.getState().flags).toBe("none");

    // Removing the last specific kind returns to "none".
    store.toggleFlagKind("blue");
    store.removeFlagKind("blue");
    expect(useSidebarFiltersStore.getState().flags).toBe("none");
  });

  it("defensively parses malformed storage payloads and syncs via storage events", () => {
    expect(parseSidebarFilters(null)).toEqual({ states: [], flags: "none" });
    expect(parseSidebarFilters(["bad"])).toEqual({ states: [], flags: "none" });
    expect(
      parseSidebarFilters({
        states: ["in_progress", "unknown", "in_progress"],
        flags: ["red", "purple", "red"],
      }),
    ).toEqual({ states: ["in_progress"], flags: ["red"] });

    localStorage.setItem(
      SIDEBAR_FILTERS_STORAGE_KEY,
      JSON.stringify({ states: ["attention"], flags: "any" }),
    );
    window.dispatchEvent(new StorageEvent("storage", { key: SIDEBAR_FILTERS_STORAGE_KEY }));
    expect(useSidebarFiltersStore.getState().states).toEqual(["attention"]);
    expect(useSidebarFiltersStore.getState().flags).toBe("any");

    useSidebarFiltersStore.getState().clearAll();
    expect(hasActiveSidebarFilters(useSidebarFiltersStore.getState())).toBe(false);
  });

  it("hydrates a saved filter when the module loads, as after a page reload", async () => {
    localStorage.setItem(
      SIDEBAR_FILTERS_STORAGE_KEY,
      JSON.stringify({ states: ["waiting_on_you"], flags: ["blue"] }),
    );
    vi.resetModules();
    const fresh = await import("./sidebarFilters");
    expect(fresh.useSidebarFiltersStore.getState().states).toEqual(["waiting_on_you"]);
    expect(fresh.useSidebarFiltersStore.getState().flags).toEqual(["blue"]);
    expect(fresh.useSidebarFiltersStore.getState().environment).toBe("all");
  });

  it("falls back when storage contains invalid JSON or storage access is blocked", () => {
    localStorage.setItem(SIDEBAR_FILTERS_STORAGE_KEY, "{broken");
    window.dispatchEvent(new StorageEvent("storage", { key: SIDEBAR_FILTERS_STORAGE_KEY }));
    expect(useSidebarFiltersStore.getState().states).toEqual([]);
    expect(useSidebarFiltersStore.getState().flags).toBe("none");

    const getItem = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    window.dispatchEvent(new StorageEvent("storage", { key: SIDEBAR_FILTERS_STORAGE_KEY }));
    expect(hasActiveSidebarFilters(useSidebarFiltersStore.getState())).toBe(false);
    getItem.mockRestore();

    const setItem = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    expect(() => useSidebarFiltersStore.getState().toggleState("in_progress")).not.toThrow();
    expect(useSidebarFiltersStore.getState().states).toEqual(["in_progress"]);
    setItem.mockRestore();
  });
});
