import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { APP_ZOOM_WIDE_SCREEN_PX, defaultAppZoomLevel } from "@/lib/appZoom";

const KEY = "jarvis.appZoom.v1";

/** A fresh copy of the store, as a window that just started reads it. */
async function start(screenWidth: number) {
  vi.resetModules();
  Object.defineProperty(window.screen, "width", { configurable: true, value: screenWidth });
  return (await import("@/store/appZoomSettings")).useAppZoomSettings;
}

const stored = () => JSON.parse(localStorage.getItem(KEY) ?? "null") as { level: number; start?: number; seeded?: boolean; enabled: boolean } | null;
const realWidth = window.screen.width;

beforeEach(() => localStorage.clear());
afterEach(() => Object.defineProperty(window.screen, "width", { configurable: true, value: realWidth }));

describe("the level a window starts at", () => {
  it("is 125 % from a full-HD-wide screen up and 100 % on a smaller one", () => {
    expect(defaultAppZoomLevel(2560)).toBe(1.25);
    expect(defaultAppZoomLevel(APP_ZOOM_WIDE_SCREEN_PX)).toBe(1.25);
    expect(defaultAppZoomLevel(APP_ZOOM_WIDE_SCREEN_PX - 1)).toBe(1);
    expect(defaultAppZoomLevel(1366)).toBe(1);
    // A screen that reports nothing is not a large one.
    expect(defaultAppZoomLevel(0)).toBe(1);
  });

  it("is settled once on a first start and stored like a level the person picked", async () => {
    const store = await start(2560);
    expect(store.getState().level).toBe(1.25);
    expect(stored()).toMatchObject({ level: 1.25, seeded: true });
  });

  it("stays 100 % on a laptop screen", async () => {
    const store = await start(1536);
    expect(store.getState().level).toBe(1);
    expect(stored()).toMatchObject({ level: 1, seeded: true });
  });

  it("is not worked out again: the engine zoom shrinks the screen's CSS width", async () => {
    await start(1920);
    expect(stored()?.level).toBe(1.25);
    // The same monitor at 125 % reports 1536 CSS pixels.
    const again = await start(1536);
    expect(again.getState().level).toBe(1.25);
  });

  it("takes an older profile's untouched 100 % as never picked, once", async () => {
    localStorage.setItem(KEY, JSON.stringify({ enabled: false, bindings: {}, level: 1 }));
    const store = await start(2560);
    expect(store.getState().level).toBe(1.25);
    // What the person did set is kept.
    expect(store.getState().enabled).toBe(false);
    expect(stored()).toMatchObject({ level: 1.25, seeded: true, enabled: false });
  });

  it("keeps a level an older profile picked by hand", async () => {
    localStorage.setItem(KEY, JSON.stringify({ enabled: true, bindings: {}, level: 1.5 }));
    const store = await start(2560);
    expect(store.getState().level).toBe(1.5);
    localStorage.setItem(KEY, JSON.stringify({ enabled: true, bindings: {}, level: 0.9 }));
    expect((await start(2560)).getState().level).toBe(0.9);
  });

  it("keeps 100 % once the person chose it on a large screen", async () => {
    const store = await start(2560);
    store.getState().setLevel(1);
    expect(stored()).toMatchObject({ level: 1, seeded: true });
    expect((await start(2560)).getState().level).toBe(1);
  });

  it("remembers the start level beside the picked one, so a reset has somewhere to go back to", async () => {
    const store = await start(2560);
    store.getState().setLevel(1.1);
    expect(stored()).toMatchObject({ level: 1.1, start: 1.25 });
    const again = await start(1536);
    expect(again.getState()).toMatchObject({ level: 1.1, start: 1.25 });
  });

  it("gives a profile settled before start levels were kept its start level, and leaves its level alone", async () => {
    localStorage.setItem(KEY, JSON.stringify({ enabled: true, bindings: {}, level: 1.1, seeded: true }));
    expect((await start(2560)).getState()).toMatchObject({ level: 1.1, start: 1.25 });
    expect(stored()).toMatchObject({ level: 1.1, start: 1.25, seeded: true });
    // Also a 100 % somebody chose there.
    localStorage.setItem(KEY, JSON.stringify({ enabled: true, bindings: {}, level: 1, seeded: true }));
    expect((await start(2560)).getState()).toMatchObject({ level: 1, start: 1.25 });
  });

  it("falls back to this screen's start level when storage is unreadable", async () => {
    localStorage.setItem(KEY, "{not json");
    expect((await start(2560)).getState().level).toBe(1.25);
  });
});
