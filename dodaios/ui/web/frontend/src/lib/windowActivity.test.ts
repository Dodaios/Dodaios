import { afterEach, describe, expect, it, vi } from "vitest";
import {
  isWindowActive,
  isWindowPaused,
  isWindowVisible,
  resetWindowActivityForTests,
  subscribeWindowActivity,
  subscribeWindowVisibility,
} from "./windowActivity";

function setDocumentHidden(hidden: boolean): void {
  Object.defineProperty(document, "hidden", {
    configurable: true,
    value: hidden,
  });
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    value: hidden ? "hidden" : "visible",
  });
}

afterEach(() => {
  vi.useRealTimers();
  setDocumentHidden(false);
  delete (window as unknown as { dodaiosDesktop?: unknown }).dodaiosDesktop;
  resetWindowActivityForTests();
});

describe("windowActivity", () => {
  it("keeps a visible second window painting and publishes a restore without another click", async () => {
    vi.useFakeTimers();
    let report!: (state: { visible: boolean; focused: boolean }) => void;
    let initial!: (state: { visible: boolean; focused: boolean }) => void;
    Object.assign(window, { dodaiosDesktop: {
      getWindowActivity: () => new Promise((resolve) => { initial = resolve; }),
      onWindowActivity: (fn: typeof report) => { report = fn; return () => {}; },
    } });
    const seen: boolean[] = [];
    const off = subscribeWindowVisibility(() => seen.push(isWindowVisible()));
    report({ visible: false, focused: false });
    expect(document.documentElement.hasAttribute("data-window-hidden")).toBe(true);
    report({ visible: true, focused: false });
    initial({ visible: false, focused: false });
    await vi.advanceTimersByTimeAsync(2500);
    expect(isWindowPaused()).toBe(true);
    expect(isWindowVisible()).toBe(true);
    expect(seen).toEqual([false, true]);
    expect(document.documentElement.hasAttribute("data-window-hidden")).toBe(false);
    off();
  });

  it("reconciles a missed desktop restore on focus, and ignores a late snapshot after a newer event", async () => {
    let report!: (state: boolean) => void;
    const read = vi.fn().mockResolvedValueOnce(false).mockResolvedValue(true);
    Object.assign(window, { dodaiosDesktop: {
      getWindowActivity: read,
      onWindowActivity: (fn: typeof report) => { report = fn; return () => {}; },
    } });
    isWindowVisible();
    await Promise.resolve();
    expect(isWindowVisible()).toBe(false);
    window.dispatchEvent(new Event("focus"));
    await Promise.resolve();
    expect(isWindowVisible()).toBe(true);
    report(false);
    window.dispatchEvent(new Event("focus"));
    report(false);
    await Promise.resolve();
    expect(isWindowVisible()).toBe(false);
  });

  it("toggles data-window-paused on document.hidden visibilitychange", () => {
    resetWindowActivityForTests();
    const seen: boolean[] = [];
    const unsubscribe = subscribeWindowActivity(() => seen.push(isWindowActive()));

    expect(isWindowActive()).toBe(true);
    expect(isWindowPaused()).toBe(false);
    expect(document.documentElement.dataset.windowPaused).toBeUndefined();

    setDocumentHidden(true);
    document.dispatchEvent(new Event("visibilitychange"));

    expect(isWindowActive()).toBe(false);
    expect(isWindowPaused()).toBe(true);
    expect(document.documentElement.dataset.windowPaused).toBe("true");
    expect(seen).toEqual([false]);

    setDocumentHidden(false);
    document.dispatchEvent(new Event("visibilitychange"));

    expect(isWindowActive()).toBe(true);
    expect(isWindowPaused()).toBe(false);
    expect(document.documentElement.dataset.windowPaused).toBeUndefined();
    expect(seen).toEqual([false, true]);

    unsubscribe();
  });

  it("pauses after the blur grace period and resumes immediately on focus", () => {
    vi.useFakeTimers();
    resetWindowActivityForTests();
    const seen: boolean[] = [];
    const unsubscribe = subscribeWindowActivity(() => seen.push(isWindowActive()));

    window.dispatchEvent(new Event("blur"));
    expect(isWindowActive()).toBe(true);

    vi.advanceTimersByTime(2_100);
    expect(isWindowPaused()).toBe(true);
    expect(document.documentElement.dataset.windowPaused).toBe("true");
    expect(seen).toEqual([false]);

    window.dispatchEvent(new Event("focus"));
    expect(isWindowActive()).toBe(true);
    expect(document.documentElement.dataset.windowPaused).toBeUndefined();
    expect(seen).toEqual([false, true]);

    unsubscribe();
  });

  it("honors the Electron preload onWindowActivity bridge", () => {
    const holder: {
      listener: ((state: { active?: boolean; visible?: boolean; minimized?: boolean }) => void) | null;
    } = { listener: null };
    (window as unknown as {
      dodaiosDesktop?: {
        onWindowActivity?: (cb: (state: { active?: boolean; visible?: boolean; minimized?: boolean }) => void) => () => void;
      };
    }).dodaiosDesktop = {
      onWindowActivity: (cb) => {
        holder.listener = cb;
        return () => {
          holder.listener = null;
        };
      },
    };

    resetWindowActivityForTests();
    const seen: boolean[] = [];
    const unsubscribe = subscribeWindowActivity(() => seen.push(isWindowActive()));

    expect(holder.listener).not.toBeNull();
    holder.listener?.({ active: false, minimized: true });
    expect(isWindowPaused()).toBe(true);
    expect(document.documentElement.dataset.windowPaused).toBe("true");

    holder.listener?.({ active: true, minimized: false });
    expect(isWindowActive()).toBe(true);
    expect(document.documentElement.dataset.windowPaused).toBeUndefined();
    expect(seen).toEqual([false, true]);

    unsubscribe();
  });
});
