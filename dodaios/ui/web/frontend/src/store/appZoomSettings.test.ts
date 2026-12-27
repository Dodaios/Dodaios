import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { defaultAppZoomLevel } from "@/lib/appZoom";

const KEY = "jarvis.appZoom.v1";
const FULL_HD = [1920, 1080] as const;
const QHD = [2560, 1440] as const;
const LAPTOP = [1536, 864] as const;

function putOnScreen([width, height]: readonly [number, number]) {
  Object.defineProperty(window.screen, "width", { configurable: true, value: width });
  Object.defineProperty(window.screen, "height", { configurable: true, value: height });
}

/** A fresh copy of the store, as a window that just started reads it. */
async function start(screen: readonly [number, number]) {
  vi.resetModules();
  putOnScreen(screen);
  return await import("@/store/appZoomSettings");
}

const levels = async (screen: readonly [number, number]) => {
  const { level, start: from } = (await start(screen)).useAppZoomSettings.getState();
  return { level, start: from };
};
const store = (value: object) => localStorage.setItem(KEY, JSON.stringify({ enabled: true, bindings: {}, ...value }));
const realScreen = [window.screen.width, window.screen.height] as const;

beforeEach(() => localStorage.clear());
afterEach(() => putOnScreen(realScreen));

describe("the level a window starts at", () => {
  it.each([
    ["a laptop", 1536, 864, 1],
    ["full HD", 1920, 1080, 1],
    ["1920 x 1200", 1920, 1200, 1],
    ["an ultrawide full-HD screen", 2560, 1080, 1],
    ["2560 x 1440, also 4K at 150 %", 2560, 1440, 1.1],
    ["an ultrawide 3440 x 1440", 3440, 1440, 1.1],
    ["2560 x 1440 turned upright", 1440, 2560, 1.1],
    ["4K without scaling", 3840, 2160, 1.25],
    ["a screen that reports nothing", 0, 0, 1],
  ])("on %s", (_name, width, height, level) => {
    expect(defaultAppZoomLevel({ width, height })).toBe(level);
  });

  it("follows the screen while nobody picked a level", async () => {
    expect(await levels(QHD)).toEqual({ level: 1.1, start: 1.1 });
    // Saving another setting is not picking a level.
    (await start(QHD)).useAppZoomSettings.getState().setEnabled(false);
    expect(await levels(FULL_HD)).toEqual({ level: 1, start: 1 });
  });

  it("moves a window that stood at the old 125 % start to the new one", async () => {
    store({ level: 1.25, start: 1.25, seeded: true });
    expect(await levels(QHD)).toEqual({ level: 1.1, start: 1.1 });
    expect(await levels(FULL_HD)).toEqual({ level: 1, start: 1 });
  });

  it("keeps a picked level on every screen", async () => {
    store({ level: 1, start: 1.25, seeded: true });
    expect(await levels(QHD)).toEqual({ level: 1, start: 1.1 });
    (await start(QHD)).useAppZoomSettings.getState().setLevel(1.5);
    expect(await levels(LAPTOP)).toEqual({ level: 1.5, start: 1 });
  });

  it("follows the screen again after a reset", async () => {
    const { useAppZoomSettings } = await start(QHD);
    useAppZoomSettings.getState().setLevel(1.5);
    useAppZoomSettings.getState().setLevel(useAppZoomSettings.getState().start);
    expect((await levels(FULL_HD)).level).toBe(1);
  });

  it("takes the 100 % of storage without a start level as never picked, and keeps any other", async () => {
    store({ enabled: false, level: 1 });
    const { useAppZoomSettings } = await start(QHD);
    expect(useAppZoomSettings.getState()).toMatchObject({ level: 1.1, enabled: false });
    store({ level: 0.9 });
    expect((await levels(QHD)).level).toBe(0.9);
  });

  it("falls back to this screen's start level when storage is unreadable", async () => {
    localStorage.setItem(KEY, "{not json");
    expect((await levels(QHD)).level).toBe(1.1);
  });
});

describe("a window moved to another screen", () => {
  it("takes the new start level over, and leaves a picked level alone", async () => {
    const { followScreenZoom, useAppZoomSettings } = await start(QHD);
    putOnScreen(FULL_HD);
    followScreenZoom();
    expect(useAppZoomSettings.getState()).toMatchObject({ level: 1, start: 1 });

    useAppZoomSettings.getState().setLevel(1.5);
    putOnScreen(QHD);
    followScreenZoom();
    expect(useAppZoomSettings.getState()).toMatchObject({ level: 1.5, start: 1.1 });
  });
});
